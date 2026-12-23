"""
Gzip compression for responses.

A response is compressed when the client asks for gzip in ``Accept-Encoding``,
it is not encoded already, and its body is big enough that the saved bytes are
worth the CPU. The ``gzip`` setting turns the whole thing off for deployments
where a proxy in front of Datasette compresses instead.
"""

from __future__ import annotations

import gzip

# Below this many bytes the gzip header and the CPU cost outweigh the saving.
MINIMUM_SIZE = 500

# Bodies larger than this are streamed through uncompressed. Datasette sends
# database downloads through the same middleware, and buffering one of those to
# compress it would cost more memory than the bandwidth it saves.
MAXIMUM_SIZE = 10 * 1024 * 1024

# Response types that compress well. Everything else, images and archives for
# example, is passed through untouched.
COMPRESSIBLE_TYPES = (
    "application/atom+xml",
    "application/javascript",
    "application/json",
    "application/rss+xml",
    "application/xml",
    "image/svg+xml",
    "text/",
)


def accepts_gzip(scope) -> bool:
    "Whether the request asks for a gzip encoded response."
    for name, value in scope.get("headers") or []:
        if name == b"accept-encoding":
            for coding in value.decode("latin-1").split(","):
                name, _, parameters = coding.partition(";")
                if name.strip() != "gzip":
                    continue
                return _quality(parameters) > 0  # an explicit "gzip;q=0" refuses it
            return False
    return False


def _quality(parameters: str) -> float:
    for parameter in parameters.split(";"):
        key, _, value = parameter.partition("=")
        if key.strip() == "q":
            try:
                return float(value.strip())
            except ValueError:
                return 0.0  # an unreadable quality is no permission to compress
    return 1.0


def _header(headers, name: bytes):
    for key, value in headers:
        if key == name:
            return value
    return None


def _is_compressible(content_type: bytes | None) -> bool:
    if content_type is None:
        return False
    media_type = content_type.decode("latin-1").split(";")[0].strip().lower()
    return any(media_type == kind or (kind.endswith("/") and media_type.startswith(kind)) for kind in COMPRESSIBLE_TYPES)


class GzipMiddleware:
    def __init__(self, app, datasette):
        self.app = app
        self.datasette = datasette

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.datasette.setting("gzip"):
            await self.app(scope, receive, send)
            return
        # Even a response the client wants uncompressed varies by Accept-Encoding,
        # so the responder wraps every response while the setting is on
        await self.app(scope, receive, _GzipResponder(send, compress=accepts_gzip(scope)))


class _GzipResponder:
    "Buffers one response so that it can be compressed before it is sent."

    def __init__(self, send, *, compress: bool):
        self._send = send
        self._compress = compress
        self._start = None
        self._body = bytearray()
        self._flushed = False

    async def __call__(self, message):
        if message["type"] == "http.response.start":
            self._start = message
            return
        if message["type"] != "http.response.body" or self._flushed:
            await self._send(message)
            return
        self._body += message.get("body") or b""
        if message.get("more_body"):
            if len(self._body) > MAXIMUM_SIZE:
                await self._flush_uncompressed()
            return
        await self._finish()

    async def _flush_uncompressed(self):
        self._flushed = True
        await self._send(self._start)
        if self._body:
            await self._send({"type": "http.response.body", "body": bytes(self._body)})

    async def _finish(self):
        self._flushed = True
        start = self._start
        headers = list(start.get("headers") or [])
        content_type = _header(headers, b"content-type")
        status = start.get("status", 200)
        compressible = (
            200 <= status < 300
            and _header(headers, b"content-encoding") is None
            and _header(headers, b"content-range") is None
            and _is_compressible(content_type)
            and not _no_transform(headers)
        )
        if compressible:
            headers = _add_vary(headers)
        if compressible and self._compress and MINIMUM_SIZE <= len(self._body) <= MAXIMUM_SIZE:
            compressed = gzip.compress(bytes(self._body), compresslevel=6, mtime=0)
            if len(compressed) < len(self._body):
                headers = [(key, value) for key, value in headers if key != b"content-length"]
                headers.append((b"content-encoding", b"gzip"))
                headers.append((b"content-length", str(len(compressed)).encode("latin-1")))
                await self._send({**start, "headers": headers})
                await self._send({"type": "http.response.body", "body": compressed})
                return
        await self._send({**start, "headers": headers})
        await self._send({"type": "http.response.body", "body": bytes(self._body)})


def _no_transform(headers) -> bool:
    cache_control = _header(headers, b"cache-control")
    return cache_control is not None and b"no-transform" in cache_control.lower()


def _add_vary(headers):
    "Add ``Accept-Encoding`` to ``Vary`` so that a cache keeps the variants apart."
    vary = _header(headers, b"vary")
    if vary is None:
        return [*headers, (b"vary", b"accept-encoding")]
    if b"accept-encoding" in vary.lower() or b"*" in vary:
        return headers
    return [(key, value + b", accept-encoding") if key == b"vary" else (key, value) for key, value in headers]
