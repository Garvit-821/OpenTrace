from pathlib import Path

from fastapi.testclient import TestClient

from opentrace_server.app import create_app
from opentrace_server.settings import Settings


def _settings(web_dist: Path | None) -> Settings:
    return Settings(
        _env_file=None,
        OPENTRACE_ENV="test",
        OPENTRACE_SECRET_KEY="test-secret",
        OPENTRACE_WEB_DIST=str(web_dist) if web_dist is not None else None,
    )  # type: ignore[call-arg]


def test_spa_serves_index_assets_and_blocks_traversal_and_api_fallback(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>SPA</body></html>", encoding="utf-8")
    (assets / "main-abc.js").write_text("console.log('ok');", encoding="utf-8")

    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    (dist / "escape.txt").symlink_to(outside)

    app = create_app(_settings(dist))
    with TestClient(app, raise_server_exceptions=False) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "SPA" in root.text
        assert root.headers["cache-control"] == "no-cache"
        assert root.headers["x-content-type-options"] == "nosniff"
        assert root.headers["x-frame-options"] == "DENY"

        # SPA client routes fall back to index.html; HEAD works too.
        spa = client.get("/projects/123")
        assert spa.status_code == 200
        assert "SPA" in spa.text
        assert client.head("/login").status_code == 200

        # Built JS assets are served with immutable cache headers; missing /assets/ file stays 404.
        js = client.get("/assets/main-abc.js")
        assert js.status_code == 200
        assert "console.log('ok')" in js.text
        assert js.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert client.get("/assets/missing.js").status_code == 404

        # API 404s never fall back to index.html; non-GET methods never serve SPA HTML.
        api_404 = client.get("/api/v1/does-not-exist")
        assert api_404.status_code == 404
        assert api_404.json()["error"]["code"] == "not_found"
        assert client.get("/api").status_code == 404
        assert client.post("/projects/123").status_code == 404

        # Traversal and symlinks never serve outside files (fall back to index.html or 404, never secret.txt).
        for probe in ("/%2e%2e/secret.txt", "/assets/../secret.txt", "/escape.txt"):
            r = client.get(probe)
            assert "top-secret" not in r.text


def test_missing_or_symlinked_web_dist_does_not_serve_spa(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    sym = tmp_path / "sym-dist"
    sym.symlink_to(real)

    for candidate in (None, tmp_path / "missing", sym):
        app = create_app(_settings(candidate))
        with TestClient(app, raise_server_exceptions=False) as client:
            assert client.get("/").status_code == 404
            assert client.get("/api/v1/health/live").status_code == 200
