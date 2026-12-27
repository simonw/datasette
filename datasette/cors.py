"""
Configuration for the ``cors:`` block in ``datasette.yaml``, which lists the
origins that are allowed to make cross-origin requests to Datasette.
"""

from __future__ import annotations

import dataclasses
import re
import urllib.parse

from .utils import StartupError

DEFAULT_PORTS = {"http": 80, "https": 443}

_PATTERN_RE = re.compile(
    r"""
    ^(?P<scheme>[a-z][a-z0-9+.\-]*)://
    (?P<host>
        \[[0-9a-f:.]+\]            # IPv6 address
        | (?:\*\.)?[^:/\[\]*\s]+   # hostname, optionally starting *.
    )
    (?::(?P<port>[0-9]+|\*))?
    /?$
    """,
    re.VERBOSE | re.IGNORECASE,
)


@dataclasses.dataclass(frozen=True)
class OriginPattern:
    "One entry in the list of allowed origins."

    scheme: str
    # The host for an exact match, or the part after "*." for a wildcard
    host: str
    wildcard_subdomains: bool
    # None means the default port for the scheme, "*" means any port
    port: int | str | None

    @classmethod
    def parse(cls, value: str) -> OriginPattern:
        original = value
        value = value.strip()
        if value.lower() == "null":
            raise ValueError(
                '"null" cannot be allowed: it is the origin of sandboxed '
                "iframes and local files, which any site can create"
            )
        if "://" not in value:
            # A bare host such as example.com means https://example.com
            value = "https://" + value
        match = _PATTERN_RE.match(value)
        if not match:
            raise ValueError(
                f"{original!r} is not a valid origin, expected something like "
                "https://example.com, https://*.example.com or http://localhost:*"
            )
        scheme = match.group("scheme").lower()
        host = match.group("host").lower()
        wildcard_subdomains = host.startswith("*.")
        if wildcard_subdomains:
            host = host[2:]
        port = match.group("port")
        if port is not None and port != "*":
            port = int(port)
            if not 0 < port < 65536:
                raise ValueError(f"{original!r} has an invalid port")
            if port == DEFAULT_PORTS.get(scheme):
                port = None
        return cls(
            scheme=scheme,
            host=host,
            wildcard_subdomains=wildcard_subdomains,
            port=port,
        )

    def matches(self, scheme: str, host: str, port: int | None) -> bool:
        if scheme != self.scheme:
            return False
        if self.wildcard_subdomains:
            # The dot stops *.example.com matching evilexample.com, and
            # example.com itself is not a subdomain of example.com
            if not host.endswith("." + self.host):
                return False
        elif host != self.host:
            return False
        if self.port == "*":
            return True
        return port == self.port


def _parse_origin_header(origin: str) -> tuple[str, str, int | None] | None:
    """
    Split an ``Origin`` request header into ``(scheme, host, port)``, with
    ``port`` set to ``None`` for the scheme's default port. Returns ``None``
    for anything that is not a single, well-formed origin.
    """
    if any(c in origin for c in "\r\n\t?#") or origin.endswith(":"):
        return None
    try:
        parsed = urllib.parse.urlsplit(origin)
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not 0 < port < 65536:
        return None
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host or parsed.path or parsed.query or parsed.fragment:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if host.startswith("[") or ":" in host:
        # urlsplit strips the brackets from IPv6 addresses
        host = f"[{host.strip('[]')}]"
    if port == DEFAULT_PORTS.get(scheme):
        port = None
    return scheme, host, port


@dataclasses.dataclass(frozen=True)
class CorsConfig:
    "The parsed ``cors:`` block of ``datasette.yaml``."

    allow_all: bool
    origins: tuple[OriginPattern, ...]

    def origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return False
        if self.allow_all:
            return True
        parts = _parse_origin_header(origin)
        if parts is None:
            return False
        return any(pattern.matches(*parts) for pattern in self.origins)


def parse_cors_config(value) -> CorsConfig | None:
    """
    Validate the ``cors:`` block from ``datasette.yaml``. Returns ``None`` if
    there is no block, or if it does not list any origins.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise StartupError(
            "cors in the config file should be an object with an origins key"
        )
    unknown = set(value) - {"origins"}
    if unknown:
        raise StartupError(
            "Invalid key in cors config: {}".format(", ".join(sorted(unknown)))
        )
    origins = value.get("origins")
    if origins is None:
        return None
    if not isinstance(origins, list) or not all(
        isinstance(origin, str) for origin in origins
    ):
        raise StartupError(
            "cors origins in the config file should be a list of strings"
        )
    if not origins:
        return None
    if any(origin.strip() == "*" for origin in origins):
        return CorsConfig(allow_all=True, origins=())
    patterns = []
    for origin in origins:
        try:
            patterns.append(OriginPattern.parse(origin))
        except ValueError as ex:
            raise StartupError(f"Invalid cors origin in config file: {ex}")
    return CorsConfig(allow_all=False, origins=tuple(patterns))
