"""Same-origin static serving and SPA fallback for the built dashboard (`OPENTRACE_WEB_DIST`, D-016)."""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

log = logging.getLogger(__name__)
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    ),
}


def _safe_candidate(raw_root: Path, resolved_root: Path, decoded_path: str) -> Path | None:
    if raw_root.is_symlink() or resolved_root.is_symlink():
        return None
    rel = decoded_path.lstrip("/")
    if not rel or "\\" in rel or "\x00" in rel:
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    cur = resolved_root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    if not cur.resolve().is_relative_to(resolved_root):
        return None
    return cur if cur.is_file() else None


def _file_response(path: Path, *, immutable: bool) -> FileResponse:
    media_type, _ = mimetypes.guess_type(path.name)
    headers = {
        **_SECURITY_HEADERS,
        "Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache",
    }
    return FileResponse(
        path,
        media_type=media_type or "application/octet-stream",
        headers=headers,
    )


class SpaFallbackMiddleware(BaseHTTPMiddleware):
    """Serve static assets and SPA `index.html` for non-API GET/HEAD 404s."""

    def __init__(self, app: ASGIApp, web_dist: Path) -> None:
        super().__init__(app)
        self._raw_root = web_dist.absolute()
        self._root = web_dist.resolve()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        if response.status_code != 404 or request.method not in {"GET", "HEAD"}:
            return response
        path = "/" + unquote(request.url.path).lstrip("/")
        if path == "/api" or path.startswith("/api/"):
            return response
        if self._raw_root.is_symlink():
            return response
        index = self._root / "index.html"
        if index.is_symlink() or not index.is_file() or not index.resolve().is_relative_to(self._root):
            return response

        asset = _safe_candidate(self._raw_root, self._root, path)
        if asset is not None:
            is_hashed_asset = path.startswith("/assets/") and asset.name != "index.html"
            return _file_response(asset, immutable=is_hashed_asset)
        # Missing specific file extensions inside /assets/ stay 404 rather than serving HTML.
        if path.startswith("/assets/"):
            return response
        return _file_response(index, immutable=False)


def install(app: FastAPI, web_dist: Path | None) -> None:
    if web_dist is None:
        return
    index = web_dist / "index.html"
    if web_dist.is_symlink() or index.is_symlink() or not index.is_file():
        log.warning("OPENTRACE_WEB_DIST is not a directory containing index.html")
        return
    app.add_middleware(SpaFallbackMiddleware, web_dist=web_dist)
