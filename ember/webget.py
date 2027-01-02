"""Fetch one document from the public internet, for the offline library.

Ember itself works without the internet. This is only used when somebody asks for a document by its address. It
never talks to a computer in the house: the address that was really connected to is checked, also after a redirect.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

MAX_BYTES = 100_000_000
CONNECT_SEC = 30
BLOCK = 1 << 16
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; library-helper)"}


class WebError(RuntimeError):
    """The document could not be fetched. The message is written for the user."""


def _only_public(conn: http.client.HTTPConnection) -> None:
    """Checked after connecting, so a name that changes its address in between gains nothing."""
    address = ipaddress.ip_address(conn.sock.getpeername()[0].split("%")[0])
    if not address.is_global:
        conn.close()
        raise WebError("That address is inside a private network, so it was not opened.")


class _Plain(http.client.HTTPConnection):
    def connect(self) -> None:
        super().connect()
        _only_public(self)


class _Secure(http.client.HTTPSConnection):
    def connect(self) -> None:
        super().connect()
        _only_public(self)


class _PlainHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Plain, req)


class _SecureHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Secure, req)


def _opener() -> urllib.request.OpenerDirector:
    made = urllib.request.OpenerDirector()
    for handler in (_PlainHandler(), _SecureHandler(), urllib.request.HTTPRedirectHandler(),
                    urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        made.add_handler(handler)  # no proxy, no file:, no ftp:
    return made


def get(url: str, limit: int = MAX_BYTES) -> tuple[bytes, str]:
    """(the bytes, the address they came from in the end)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise WebError("Only a plain http or https address can be fetched.")
    safe = urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~"),
                                                  query=parts.query.replace(" ", "%20"), fragment=""))
    request = urllib.request.Request(safe, headers=HEADERS)  # noqa: S310  # http and https only, checked above
    try:
        with _opener().open(request, timeout=CONNECT_SEC) as answer:
            return _read(answer, limit), str(answer.geturl())
    except urllib.error.HTTPError as exc:
        raise WebError(f"The site answered {exc.code} ({exc.reason}) for {url}. Use another source.") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise WebError(f"Could not reach {parts.hostname}: {exc}. Is this computer on the internet?") from exc


def _read(answer: Any, limit: int) -> bytes:
    out = bytearray()
    for _ in range(limit // BLOCK + 2):
        block = answer.read(BLOCK)
        if not block:
            return bytes(out)
        out += block
        if len(out) > limit:
            break
    raise WebError(f"The file is larger than {limit // 1_000_000} MB, so it was not kept.")


def get_json(url: str) -> Any:
    data, _ = get(url, 8_000_000)
    try:
        return json.loads(data)
    except ValueError as exc:
        raise WebError(f"{urllib.parse.urlsplit(url).hostname} did not answer with a list.") from exc
