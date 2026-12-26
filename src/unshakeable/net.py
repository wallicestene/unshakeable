"""Tiny HTTP helpers on the standard library, for calls through the Sprites connector gateway.

The gateway adds credentials itself, so nothing here ever handles a key.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Optional

GATEWAY_LIST = "http://sprite.internal/v1/gateway/list"


class HTTPError(RuntimeError):
    def __init__(self, status: int, body: bytes, url: str):
        self.status, self.body, self.url = status, body, url
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:200]!r}")


@dataclass
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body or b"null")


def request(
    method: str,
    url: str,
    *,
    json_body: Any = None,
    data: Optional[bytes] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 60,
) -> Response:
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Response(r.status, dict(r.headers), r.read())
    except urllib.error.HTTPError as e:
        raise HTTPError(e.code, e.read(), url) from None


def get_json(url: str, **kw) -> Any:
    return request("GET", url, **kw).json()


def post_json(url: str, body: Any, **kw) -> Any:
    return request("POST", url, json_body=body, **kw).json()


def gateways() -> dict[str, str]:
    """The connectors this Sprite may use, as {name: gateway base URL}.

    Custom API connectors are listed under their display name (ours: "openrouter").
    """
    listing = get_json(GATEWAY_LIST)
    out: dict[str, str] = {}
    for c in listing.get("connections", []):
        base = c.get("gateway_base_url")
        if not base:
            continue
        name = c.get("provider", "")
        if name == "custom_api":
            name = (c.get("display_name") or c.get("provider_account_name") or name).lower()
        out[name] = base.rstrip("/")
    return out


def multipart(fields: Mapping[str, str], files: Mapping[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    """Encode a multipart/form-data body. Fields come first: Box needs attributes before the file."""
    boundary = "unshakeable" + os.urandom(12).hex()
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    for name, (filename, content, ctype) in files.items():
        safe = filename.replace('"', "'").replace("\r", " ").replace("\n", " ")
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{safe}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
