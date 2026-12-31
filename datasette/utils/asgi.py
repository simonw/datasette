import asyncio
import json
import re
from http.cookies import Morsel, SimpleCookie
from mimetypes import guess_type
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, quote, urlunparse

import aiofiles
import aiofiles.os

from datasette.utils import (
    MultiParams,
    calculate_etag,
    error_body,
    sha256_file_cached,
)
from datasette.utils.multipart import (
    DEFAULT_MAX_FIELD_SIZE,
    DEFAULT_MAX_FIELDS,
    DEFAULT_MAX_FILE_SIZE,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_MEMORY_FILE_SIZE,
    DEFAULT_MAX_PART_HEADER_BYTES,
    DEFAULT_MAX_PART_HEADER_LINES,
    DEFAULT_MAX_PARTS,
    DEFAULT_MAX_REQUEST_SIZE,
    DEFAULT_MIN_FREE_DISK_BYTES,
    FormData,
    MultipartParseError,
    parse_form_data,
)

# Workaround for adding samesite support to pre 3.8 python
Morsel._reserved["samesite"] = "SameSite"
# Thanks, Starlette:
# https://github.com/encode/starlette/blob/519f575/starlette/responses.py#L17


class Base400(Exception):
    status = 400


class NotFound(Base400):
    status = 404


class DatabaseNotFound(NotFound):
    def __init__(self, database_name):
        self.database_name = database_name
        super().__init__("Database not found")


class TableNotFound(NotFound):
    def __init__(self, database_name, table):
        super().__init__("Table not found")
        self.database_name = database_name
        self.table = table


class RowNotFound(NotFound):
    def __init__(self, database_name, table, pk_values):
        super().__init__("Row not found")
        self.database_name = database_name
        self.table_name = table
        self.pk_values = pk_values


class Forbidden(Base400):
    status = 403


class BadRequest(Base400):
    status = 400


class PayloadTooLarge(Base400):
    status = 413


SAMESITE_VALUES = ("strict", "lax", "none")

# Bodies read fully into memory (post_body/post_vars/json) are capped at this
# size unless the max_post_body_bytes setting says otherwise. Kept deliberately
# far below multipart's DEFAULT_MAX_REQUEST_SIZE: that parser streams to disk,
# while these bodies are held in RAM and json.loads() can multiply their
# footprint several times over.
DEFAULT_MAX_POST_BODY_BYTES = 10 * 1024 * 1024  # 10MB


class _RequestHeaders(dict):
    """Incoming headers with lowercase keys and case-insensitive lookups."""

    def __getitem__(self, key):
        return super().__getitem__(key.lower())

    def get(self, key, default=None):
        return super().get(key.lower(), default)

    def __contains__(self, key):
        return super().__contains__(key.lower())


class Request:
    def __init__(self, scope, receive, max_post_body_bytes=DEFAULT_MAX_POST_BODY_BYTES):
        self.scope = scope
        self.receive = receive
        self.max_post_body_bytes = max_post_body_bytes

    def __repr__(self):
        return f'<asgi.Request method="{self.method}" url="{self.url}">'

    @property
    def method(self):
        return self.scope["method"]

    @property
    def url(self):
        return urlunparse(
            (self.scheme, self.host, self.path, None, self.query_string, None)
        )

    @property
    def url_vars(self):
        return (self.scope.get("url_route") or {}).get("kwargs") or {}

    @property
    def scheme(self):
        return self.scope.get("scheme") or "http"

    @property
    def headers(self):
        return _RequestHeaders(
            (k.decode("latin-1").lower(), v.decode("latin-1"))
            for k, v in self.scope.get("headers") or []
        )

    @property
    def host(self):
        return self.headers.get("host") or "localhost"

    @property
    def cookies(self):
        cookies = SimpleCookie()
        cookies.load(self.headers.get("cookie", ""))
        return {key: value.value for key, value in cookies.items()}

    @property
    def path(self):
        if self.scope.get("raw_path") is not None:
            return self.scope["raw_path"].decode("latin-1").partition("?")[0]
        else:
            path = self.scope["path"]
            if isinstance(path, str):
                return path
            else:
                return path.decode("utf-8")

    @property
    def query_string(self):
        return (self.scope.get("query_string") or b"").decode("latin-1")

    @property
    def full_path(self):
        qs = self.query_string
        return "{}{}".format(self.path, ("?" + qs) if qs else "")

    @property
    def args(self):
        return MultiParams(parse_qs(qs=self.query_string, keep_blank_values=True))

    @property
    def actor(self):
        return self.scope.get("actor", None)

    async def post_body(self, max_bytes=None):
        """
        Read the request body fully into memory.

        The body is capped at max_bytes - or self.max_post_body_bytes
        (default 10MB, set from the max_post_body_bytes setting for requests
        created by Datasette) if max_bytes is not provided. Pass max_bytes=0
        to disable the limit. Raises PayloadTooLarge (HTTP 413) if exceeded -
        oversized bodies are rejected as soon as the limit is passed, without
        buffering the rest.
        """
        if max_bytes is None:
            max_bytes = self.max_post_body_bytes
        too_large = PayloadTooLarge(
            f"Request body exceeded maximum size of {max_bytes} bytes"
        )
        if max_bytes:
            # Reject early if the client declares an oversized body
            try:
                if int(self.headers.get("content-length", "")) > max_bytes:
                    raise too_large
            except ValueError:
                # Missing or malformed - the streaming check below still applies
                pass
        chunks = []
        received = 0
        more_body = True
        while more_body:
            message = await self.receive()
            assert message["type"] == "http.request", message
            chunk = message.get("body", b"")
            received += len(chunk)
            if max_bytes and received > max_bytes:
                raise too_large
            chunks.append(chunk)
            more_body = message.get("more_body", False)
        return b"".join(chunks)

    async def post_vars(self):
        body = await self.post_body()
        return dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))

    async def json(self):
        body = await self.post_body()
        return json.loads(body)

    async def form(
        self,
        files: bool = False,
        max_file_size: int = DEFAULT_MAX_FILE_SIZE,
        max_request_size: int = DEFAULT_MAX_REQUEST_SIZE,
        max_fields: int = DEFAULT_MAX_FIELDS,
        max_files: int = DEFAULT_MAX_FILES,
        max_parts: int | None = DEFAULT_MAX_PARTS,
        max_field_size: int = DEFAULT_MAX_FIELD_SIZE,
        max_memory_file_size: int = DEFAULT_MAX_MEMORY_FILE_SIZE,
        max_part_header_bytes: int = DEFAULT_MAX_PART_HEADER_BYTES,
        max_part_header_lines: int = DEFAULT_MAX_PART_HEADER_LINES,
        min_free_disk_bytes: int = DEFAULT_MIN_FREE_DISK_BYTES,
    ) -> FormData:
        """
        Parse form data from the request body.

        Supports both application/x-www-form-urlencoded and multipart/form-data.

        Args:
            files: If True, store file uploads; if False (default), discard them
            max_file_size: Maximum size per file in bytes (default 50MB)
            max_request_size: Maximum total request size in bytes (default 100MB)
            max_fields: Maximum number of form fields (default 1000)
            max_files: Maximum number of file uploads (default 100)
            max_parts: Maximum number of multipart parts (default max_fields + max_files)
            max_field_size: Maximum size of a text field value in bytes (default 100KB)
            max_memory_file_size: Threshold before files spill to disk (default 1MB)
            max_part_header_bytes: Maximum bytes allowed in part headers (default 16KB)
            max_part_header_lines: Maximum header lines per part (default 100)
            min_free_disk_bytes: Minimum free bytes required in temp dir (default 50MB)

        Returns:
            FormData object with dict-like access to fields and files.
            Use form["key"] for first value, form.getlist("key") for all values.

        Raises:
            BadRequest: If content-type is missing, unsupported, or parsing fails
        """
        content_type = self.headers.get("content-type", "")
        if not content_type:
            raise BadRequest(
                "Missing Content-Type header; expected application/x-www-form-urlencoded "
                "or multipart/form-data"
            )

        try:
            return await parse_form_data(
                receive=self.receive,
                content_type=content_type,
                files=files,
                max_file_size=max_file_size,
                max_request_size=max_request_size,
                max_fields=max_fields,
                max_files=max_files,
                max_parts=max_parts,
                max_field_size=max_field_size,
                max_memory_file_size=max_memory_file_size,
                max_part_header_bytes=max_part_header_bytes,
                max_part_header_lines=max_part_header_lines,
                min_free_disk_bytes=min_free_disk_bytes,
            )
        except MultipartParseError as e:
            raise BadRequest(str(e))

    @classmethod
    def fake(
        cls, path_with_query_string, *, method="GET", scheme="http", url_vars=None
    ):
        """Useful for constructing Request objects for tests"""
        path, _, query_string = path_with_query_string.partition("?")
        scope = {
            "http_version": "1.1",
            "method": method,
            "path": path,
            "raw_path": path_with_query_string.encode("latin-1"),
            "query_string": query_string.encode("latin-1"),
            "scheme": scheme,
            "type": "http",
        }
        if url_vars:
            scope["url_route"] = {"kwargs": url_vars}
        return cls(scope, None)


class AsgiLifespan:
    def __init__(self, app, on_startup=None, on_shutdown=None):
        self.app = app
        on_startup = on_startup or []
        on_shutdown = on_shutdown or []
        if not isinstance(on_startup or [], list):
            on_startup = [on_startup]
        if not isinstance(on_shutdown or [], list):
            on_shutdown = [on_shutdown]
        self.on_startup = on_startup
        self.on_shutdown = on_shutdown

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    try:
                        for fn in self.on_startup:
                            await fn()
                    except Exception as e:  # noqa: BLE001
                        await send(
                            {"type": "lifespan.startup.failed", "message": str(e)}
                        )
                        return
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    try:
                        for fn in self.on_shutdown:
                            await fn()
                    except Exception as e:  # noqa: BLE001
                        await send(
                            {"type": "lifespan.shutdown.failed", "message": str(e)}
                        )
                        return
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        else:
            await self.app(scope, receive, send)


class AsgiStream:
    def __init__(
        self, stream_fn, *, status=200, headers=None, content_type="text/plain"
    ):
        self.stream_fn = stream_fn
        self.status = status
        self.headers = headers or {}
        self.content_type = content_type

    async def asgi_send(self, send):
        # Remove any existing content-type header
        headers = {k: v for k, v in self.headers.items() if k.lower() != "content-type"}
        headers["content-type"] = self.content_type
        await send(
            {
                "type": "http.response.start",
                "status": self.status,
                "headers": [
                    [key.encode("utf-8"), value.encode("utf-8")]
                    for key, value in headers.items()
                ],
            }
        )
        w = AsgiWriter(send)
        await self.stream_fn(w)
        await send({"type": "http.response.body", "body": b""})


class AsgiWriter:
    def __init__(self, send):
        self.send = send

    async def write(self, chunk):
        await self.send(
            {
                "type": "http.response.body",
                "body": chunk.encode("utf-8"),
                "more_body": True,
            }
        )


async def asgi_send_json(send, info, status=200, *, headers=None):
    headers = headers or {}
    await asgi_send(
        send,
        json.dumps(info),
        status=status,
        headers=headers,
        content_type="application/json; charset=utf-8",
    )


async def asgi_send_html(send, html, status=200, *, headers=None):
    headers = headers or {}
    await asgi_send(
        send,
        html,
        status=status,
        headers=headers,
        content_type="text/html; charset=utf-8",
    )


async def asgi_send_redirect(send, location, status=302):
    # Prevent open redirect vulnerability: collapse leading slashes and
    # backslashes down to a single slash. //example.com is a protocol-relative
    # URL, and browsers normalise backslashes to slashes so /\example.com would
    # be treated as //example.com - https://github.com/simonw/datasette/issues/2680
    location = re.sub(r"^[/\\]+", "/", location)
    await asgi_send(
        send,
        "",
        status=status,
        headers={"Location": location},
        content_type="text/html; charset=utf-8",
    )


async def asgi_send(send, content, status, *, headers=None, content_type="text/plain"):
    await asgi_start(send, status, headers=headers, content_type=content_type)
    await send({"type": "http.response.body", "body": content.encode("utf-8")})


async def asgi_start(send, status, *, headers=None, content_type="text/plain"):
    headers = headers or {}
    # Remove any existing content-type header
    headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    headers["content-type"] = content_type
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                [key.encode("latin1"), value.encode("latin1")]
                for key, value in headers.items()
            ],
        }
    )


class RangeNotSatisfiable(Exception):
    pass


_BYTE_RANGE_RE = re.compile(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", re.IGNORECASE)


def parse_byte_range(range_header: str | None, size: int) -> tuple[int, int] | None:
    """
    Parse a Range request header for a file that is ``size`` bytes long.

    Returns an inclusive ``(start, end)`` tuple, or ``None`` if the header
    should be ignored and the whole file served: it is missing or malformed,
    uses a unit other than bytes, or asks for more than one range (a server
    may answer any of those with a normal 200 response). Raises
    ``RangeNotSatisfiable`` if the range starts beyond the end of the file.
    """
    if not range_header:
        return None
    match = _BYTE_RANGE_RE.fullmatch(range_header)
    if not match:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:
        # bytes=-N means the final N bytes
        suffix_length = int(last)
        if suffix_length == 0 or size == 0:
            raise RangeNotSatisfiable()
        return max(0, size - suffix_length), size - 1
    start = int(first)
    if last and int(last) < start:
        return None
    if start >= size:
        raise RangeNotSatisfiable()
    end = min(int(last), size - 1) if last else size - 1
    return start, end


def if_range_matches(if_range: str | None, etag: str | None) -> bool:
    """
    Should a Range header be honored, given the request's If-Range header?

    If-Range holds an ETag or a date. Only an exact match against a strong
    ETag counts; Datasette sends no Last-Modified header, so a date never
    matches and the whole file is served instead.
    """
    if not if_range:
        return True
    if not etag or etag.startswith("W/"):
        return False
    return if_range.strip() == etag


async def asgi_send_file(
    send,
    filepath,
    filename=None,
    *,
    content_type=None,
    chunk_size=4096,
    headers=None,
    range_header=None,
):
    headers = headers or {}
    if filename:
        headers["content-disposition"] = (
            f'attachment; filename="{filename}"'
            if filename.isascii()
            else f"attachment; filename*=utf-8''{quote(filename, safe='')}"
        )

    size = (await aiofiles.os.stat(str(filepath))).st_size
    status = 200
    start, length = 0, size
    try:
        byte_range = parse_byte_range(range_header, size)
    except RangeNotSatisfiable:
        headers["content-range"] = f"bytes */{size}"
        await asgi_send(send, "416: Range not satisfiable", 416, headers=headers)
        return
    if byte_range:
        start, end = byte_range
        length = end - start + 1
        status = 206
        headers["content-range"] = f"bytes {start}-{end}/{size}"
    headers["content-length"] = str(length)

    async with aiofiles.open(str(filepath), mode="rb") as fp:
        await asgi_start(
            send,
            status,
            headers=headers,
            content_type=content_type or guess_type(str(filepath))[0] or "text/plain",
        )
        if start:
            await fp.seek(start)
        remaining = length
        while True:
            chunk = await fp.read(min(chunk_size, remaining)) if remaining else b""
            remaining -= len(chunk)
            # Stop early if the file shrank after it was measured
            more_body = bool(chunk) and remaining > 0
            await send(
                {"type": "http.response.body", "body": chunk, "more_body": more_body}
            )
            if not more_body:
                break


HASHED_STATIC_CACHE_CONTROL = "max-age=31536000, immutable, public"


def etag_matches(if_none_match, etag):
    """
    Does this If-None-Match request header match the ETag of the response?

    If-None-Match uses weak comparison, so a W/ prefix on either side is
    ignored. The header can be a comma-separated list of ETags, or * which
    matches any ETag.
    """
    if not if_none_match:
        return False

    def strong(value):
        return value.strip().removeprefix("W/")

    etag = strong(etag)
    return any(
        candidate.strip() == "*" or strong(candidate) == etag
        for candidate in if_none_match.split(",")
    )


def asgi_static(root_path, *, chunk_size=4096, headers=None, content_type=None):
    root_path = Path(root_path)
    static_headers = {}

    if headers:
        static_headers = headers.copy()

    async def inner_static(request, send):
        path = request.scope["url_route"]["kwargs"]["path"]
        headers = static_headers.copy()
        try:
            full_path = (root_path / path).resolve().absolute()
        except FileNotFoundError:
            await asgi_send_html(send, "404: Directory not found", 404)
            return
        if full_path.is_dir():
            await asgi_send_html(send, "403: Directory listing is not allowed", 403)
            return
        # Ensure full_path is within root_path to avoid weird "../" tricks
        try:
            full_path.relative_to(root_path.resolve())
        except ValueError:
            await asgi_send_html(send, "404: Path not inside root path", 404)
            return
        try:
            hash_value = request.args.get("_hash")
            if (
                hash_value
                and hash_value
                == sha256_file_cached(full_path, chunk_size=chunk_size)[:12]
            ):
                headers["Cache-Control"] = HASHED_STATIC_CACHE_CONTROL
            etag = await calculate_etag(full_path, chunk_size=chunk_size)
            headers["ETag"] = etag
            if etag_matches(request.headers.get("if-none-match"), etag):
                return await asgi_send(send, "", 304, headers=headers)
            headers["Accept-Ranges"] = "bytes"
            range_header = request.headers.get("range")
            if not if_range_matches(request.headers.get("if-range"), etag):
                range_header = None
            await asgi_send_file(
                send,
                full_path,
                chunk_size=chunk_size,
                headers=headers,
                range_header=range_header,
            )
        except FileNotFoundError:
            await asgi_send_html(send, "404: File not found", 404)
            return

    # Only the actual static-file handler can bypass dynamic response privacy.
    inner_static._datasette_static = True
    return inner_static


class Response:
    def __init__(
        self, body=None, *, status=200, headers=None, content_type="text/plain"
    ):
        self.body = body
        self.status = status
        self.headers = headers or {}
        self._set_cookie_headers = []
        self.content_type = content_type

    async def asgi_send(self, send):
        headers = {}
        headers.update(self.headers)
        headers["content-type"] = self.content_type
        raw_headers = [
            [key.encode("utf-8"), value.encode("utf-8")]
            for key, value in headers.items()
        ]
        for set_cookie in self._set_cookie_headers:
            raw_headers.append([b"set-cookie", set_cookie.encode("utf-8")])
        await send(
            {
                "type": "http.response.start",
                "status": self.status,
                "headers": raw_headers,
            }
        )
        body = self.body
        if hasattr(body, "__aiter__"):
            await self._asgi_send_stream(body, send)
            return
        if not isinstance(body, bytes):
            body = body.encode("utf-8")
        await send({"type": "http.response.body", "body": body})

    async def _asgi_send_stream(self, body, send):
        # An exception raised here - by the iterator, or by send() if the
        # client has gone away - propagates without the final empty chunk,
        # so the server drops the connection and the client can tell that
        # the response is incomplete.
        iterator = body.__aiter__()
        try:
            async for chunk in iterator:
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8")
                if chunk:
                    await send(
                        {
                            "type": "http.response.body",
                            "body": chunk,
                            "more_body": True,
                        }
                    )
        finally:
            # Runs the finally: blocks of an async generator that did not
            # finish, for example because the client disconnected
            aclose = getattr(iterator, "aclose", None)
            if aclose is not None:
                await aclose()
        await send({"type": "http.response.body", "body": b""})

    def set_cookie(
        self,
        key,
        value="",
        *,
        max_age=None,
        expires=None,
        path="/",
        domain=None,
        secure=False,
        httponly=False,
        samesite="lax",
    ):
        assert (
            samesite in SAMESITE_VALUES
        ), f"samesite should be one of {SAMESITE_VALUES}"
        cookie = SimpleCookie()
        cookie[key] = value
        for prop_name, prop_value in (
            ("max_age", max_age),
            ("expires", expires),
            ("path", path),
            ("domain", domain),
            ("samesite", samesite),
        ):
            if prop_value is not None:
                cookie[key][prop_name.replace("_", "-")] = prop_value
        for prop_name, prop_value in (("secure", secure), ("httponly", httponly)):
            if prop_value:
                cookie[key][prop_name] = True
        self._set_cookie_headers.append(cookie.output(header="").strip())

    @classmethod
    def html(cls, body, status=200, *, headers=None):
        return cls(
            body,
            status=status,
            headers=headers,
            content_type="text/html; charset=utf-8",
        )

    @classmethod
    def text(cls, body, status=200, *, headers=None):
        return cls(
            str(body),
            status=status,
            headers=headers,
            content_type="text/plain; charset=utf-8",
        )

    @classmethod
    def json(cls, body, status=200, *, headers=None, default=None):
        return cls(
            json.dumps(body, default=default),
            status=status,
            headers=headers,
            content_type="application/json; charset=utf-8",
        )

    @classmethod
    def stream(
        cls,
        body,
        status=200,
        *,
        headers=None,
        content_type="text/plain; charset=utf-8",
    ):
        """
        A response that is sent to the client a chunk at a time.

        body is an async iterator - usually an async generator - yielding
        strings or bytes. Strings are encoded as UTF-8.
        """
        if not hasattr(body, "__aiter__"):
            raise TypeError(
                "Response.stream() body must be an async iterator, "
                "such as an async generator"
            )
        return cls(body, status=status, headers=headers, content_type=content_type)

    @classmethod
    def error(cls, messages, status=400, *, headers=None):
        """
        A JSON error response using Datasette's standard error format.

        messages can be a single string or a list of strings. For errors
        that should content-negotiate between JSON and HTML, raise
        Forbidden, NotFound, BadRequest or DatasetteError instead and let
        Datasette's error handling hooks build the response.
        """
        return cls.json(error_body(messages, status), status=status, headers=headers)

    @classmethod
    def redirect(cls, path, status=302, *, headers=None):
        headers = headers or {}
        headers["Location"] = path
        return cls("", status=status, headers=headers)


class AsgiFileDownload:
    def __init__(
        self,
        filepath,
        filename=None,
        *,
        content_type="application/octet-stream",
        headers=None,
        range_header=None,
    ):
        self.headers = headers or {}
        self.filepath = filepath
        self.filename = filename
        self.content_type = content_type
        self.range_header = range_header

    async def asgi_send(self, send):
        return await asgi_send_file(
            send,
            self.filepath,
            filename=self.filename,
            content_type=self.content_type,
            headers=self.headers,
            range_header=self.range_header,
        )


class AsgiRunOnFirstRequest:
    def __init__(self, asgi, on_startup):
        assert isinstance(on_startup, list)
        self.asgi = asgi
        self.on_startup = on_startup
        self._started = False
        # Guards against concurrent early requests interleaving with startup:
        # without this, several requests could all observe `_started is
        # False` and proceed before any of them finish running the hooks.
        self._lock = asyncio.Lock()

    async def __call__(self, scope, receive, send):
        # Leave "lifespan" scope events alone - this shim only exists as a
        # fallback for hosts that never send them. It wraps AsgiLifespan, so
        # if it ran on_startup here too, a startup exception would escape
        # before AsgiLifespan's own try/except got a chance to turn it into
        # a lifespan.startup.failed message.
        if scope["type"] != "lifespan" and not self._started:
            async with self._lock:
                # Re-check: another request may have finished startup while
                # we were waiting for the lock.
                if not self._started:
                    for hook in self.on_startup:
                        await hook()
                    self._started = True
        return await self.asgi(scope, receive, send)
