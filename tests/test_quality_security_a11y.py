"""Tests for code quality invariants, security hardening, accessibility, and doc alignment."""

from pathlib import Path
import re

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.config import DEFAULT_GEMINI_MODELS, Settings
from app.db import _resolve_image_url, get_conn, init_db
from app.services.rate_limit import RateLimiter
from app.services.state_machine import transition_match, transition_report

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_security_headers_include_csp_and_permissions_policy(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    csp = res.headers["content-security-policy"]
    assert "form-action 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert res.headers["permissions-policy"] == "geolocation=(self), camera=(), microphone=()"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"


def test_image_path_traversal_and_seed_svg_validation(client: TestClient) -> None:
    bad = client.get("/api/reports/images/..%2F..%2Fetc%2Fpasswd")
    assert bad.status_code in (400, 404)
    bad_ext = client.get("/api/reports/images/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.exe")
    assert bad_ext.status_code == 400

    assert _resolve_image_url("seed:wallets.svg", "wallets") == "/static/seed/wallets.svg"
    assert _resolve_image_url("seed:../secret.svg", "wallets") is None
    assert _resolve_image_url("seed:wallets.svg", "documents_ids") is None


def test_decompression_bomb_rejected_cleanly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise_bomb(*args, **kwargs):
        raise Image.DecompressionBombError("Image size exceeds limit")

    monkeypatch.setattr("app.services.images.ImageOps.exif_transpose", _raise_bomb)
    from io import BytesIO

    buf = BytesIO()
    Image.new("RGB", (64, 64), color=(10, 20, 30)).save(buf, format="PNG")
    res = client.post(
        "/api/analyze-image",
        files={"image": ("bomb.png", buf.getvalue(), "image/png")},
    )
    assert res.status_code == 400
    assert "resolution" in res.json()["detail"].lower()


def test_settings_validation_rejects_invalid_bounds(tmp_path: Path) -> None:
    base = dict(
        gemini_api_key="",
        gemini_model="gemini-3.8-flash",
        gemini_fallback_models=DEFAULT_GEMINI_MODELS,
        db_path=str(tmp_path / "s.db"),
        upload_dir=str(tmp_path / "u"),
        cors_origins=["http://localhost:8080"],
        rate_limit_max_requests=10,
        rate_limit_window_seconds=60,
        gemini_timeout_seconds=5.0,
        match_distance_km=5.0,
        match_score_threshold=60,
        match_high_threshold=80,
        verification_pass_threshold=0.7,
        max_verification_attempts=3,
        report_expiry_days=60,
        seed_demo_data=False,
    )
    with pytest.raises(ValueError):
        Settings(**{**base, "max_verification_attempts": 0})
    with pytest.raises(ValueError):
        Settings(**{**base, "verification_pass_threshold": 1.5})
    with pytest.raises(ValueError):
        Settings(**{**base, "match_distance_km": -1.0})


def test_rate_limiter_prunes_stale_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr("app.services.rate_limit.time.monotonic", lambda: now)
    limiter = RateLimiter(max_requests=5, window_seconds=10)
    for i in range(1025):
        limiter.check(f"scope:10.0.{i // 256}.{i % 256}")
    assert len(limiter._buckets) == 1025

    now = 200.0
    limiter.check("scope:192.168.1.1")
    assert len(limiter._buckets) == 1


def test_state_machine_missing_entities_return_404(tmp_path: Path) -> None:
    from fastapi import HTTPException

    db_path = str(tmp_path / "sm.db")
    init_db(db_path)
    with get_conn(db_path) as conn:
        with pytest.raises(HTTPException) as exc1:
            transition_report(conn, 9999, "closed")
        assert exc1.value.status_code == 404

        with pytest.raises(HTTPException) as exc2:
            transition_match(conn, 9999, "rejected")
        assert exc2.value.status_code == 404


def test_frontend_accessibility_and_xss_invariants() -> None:
    html = (ROOT_DIR / "static" / "index.html").read_text(encoding="utf-8")
    js_files = list((ROOT_DIR / "static").rglob("*.js"))
    js = "\n".join(p.read_text(encoding="utf-8") for p in js_files)
    css = (ROOT_DIR / "static" / "style.css").read_text(encoding="utf-8")

    # Semantic landmarks, skip link, live regions, and form error bindings
    assert '<html lang="en">' in html
    assert 'class="skip-link" href="#main-content"' in html
    assert "<main id=\"main-content\"" in html
    assert "<header " in html and "<footer " in html
    assert 'aria-live="polite"' in html
    assert 'aria-describedby="wiz-desc-error"' in html
    assert 'aria-describedby="wiz-place-error"' in html
    assert 'id="close-notifs-btn"' in html

    # No inline JS handlers or unsafe HTML sinks
    assert not re.search(r"\bon(?:click|submit|change|input|load)=", html, re.IGNORECASE)
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "eval(" not in js

    # Accessibility behaviors in app.js & reduced motion in style.css
    assert 'aria-pressed' in js
    assert 'aria-invalid' in js
    assert 'Escape' in js
    assert "prefers-reduced-motion: reduce" in css
    assert ":focus-visible" in css


def test_readme_documents_actual_routes() -> None:
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    assert "/api/matches/{match_id}/handover" in readme
    assert "/api/matches/{id}/recover" not in readme
    assert "#/my-reports" in readme
    assert "#/finder" not in readme
