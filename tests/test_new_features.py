"""Tests for analyze-image, match breakdown, timeline, public browse, stats, and PIN handover."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.services.gemini import ResilientGeminiClient


def _make_png(size: tuple[int, int] = (400, 300)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color=(30, 90, 180)).save(buf, format="PNG")
    return buf.getvalue()


def _report_form(kind: str, offset_h: int = 0) -> dict[str, str]:
    ts = (datetime.now(timezone.utc) + timedelta(hours=offset_h)).isoformat()
    return {
        "kind": kind,
        "category": "electronics",
        "reporter_name": "Ravi" if kind == "lost" else "Priya",
        "reporter_contact": "ravi@example.com" if kind == "lost" else "priya@example.com",
        "description": "Black Sony WH-1000XM5 headphones in a gray zip case",
        "location_label": "Central Library",
        "lat": "37.7790",
        "lng": "-122.4150",
        "occurred_at": ts,
    }


def test_analyze_image_valid_bad_files_and_503_fallback(
    client: TestClient, test_settings: Settings
):
    # Bad MIME type -> 400
    bad_type = client.post(
        "/api/analyze-image",
        files={"image": ("bad.txt", b"hello", "text/plain")},
    )
    assert bad_type.status_code == 400

    # Oversized > 2 MB -> 413
    too_big = client.post(
        "/api/analyze-image",
        files={"image": ("big.png", b"x" * (2 * 1024 * 1024 + 5), "image/png")},
    )
    assert too_big.status_code == 413

    # Valid PNG -> 200
    ok = client.post(
        "/api/analyze-image",
        files={"image": ("item.png", _make_png(), "image/png")},
    )
    assert ok.status_code == 200
    assert ok.json()["category"] == "electronics"
    assert ok.json()["brand"] == "Sony"

    # Gemini unavailable -> friendly 503
    no_ai_app = create_app(
        settings=test_settings, gemini_client=ResilientGeminiClient(primary=None)
    )
    with TestClient(no_ai_app) as no_ai_client:
        res_503 = no_ai_client.post(
            "/api/analyze-image",
            files={"image": ("item.png", _make_png(), "image/png")},
        )
        assert res_503.status_code == 503
        assert "manual" in res_503.json()["detail"].lower()


def test_match_breakdown_with_and_without_images(client: TestClient):
    # Pair 1 without images -> image_score is None
    client.post("/api/reports", data=_report_form("lost", -3))
    client.post(
        "/api/reports",
        data={**_report_form("found", -1), "private_detail": "yellow star sticker"},
    )
    m1 = client.get("/api/matches").json()[0]
    assert m1["image_score"] is None
    assert m1["text_score"] > 0
    assert m1["time_score"] > 0
    assert m1["location_score"] > 0

    # Pair 2 with images on both reports -> image_score populated
    p2_lost = {
        **_report_form("lost", -2),
        "description": "Silver Apple iPad Air tablet inside a dark blue folio sleeve",
    }
    p2_found = {
        **_report_form("found", 0),
        "description": "Found silver Apple iPad Air tablet in a dark blue folio cover",
        "private_detail": "red cable",
    }
    assert client.post(
        "/api/reports",
        data=p2_lost,
        files={"image": ("lost.png", _make_png(), "image/png")},
    ).status_code == 201
    assert client.post(
        "/api/reports",
        data=p2_found,
        files={"image": ("found.png", _make_png(), "image/png")},
    ).status_code == 201
    matches = client.get("/api/matches").json()
    with_img = [m for m in matches if m["image_score"] is not None]
    assert len(with_img) >= 1
    assert with_img[0]["image_score"] == 90


def test_agent_timeline_requires_token_and_records_steps(client: TestClient):
    r_lost = client.post("/api/reports", data=_report_form("lost", -3)).json()
    lost_id = r_lost["report"]["id"]
    lost_token = r_lost["report_token"]

    r_found = client.post(
        "/api/reports",
        data={**_report_form("found", -1), "private_detail": "yellow star sticker"},
    ).json()
    found_token = r_found["report_token"]
    match_id = client.get("/api/matches").json()[0]["id"]

    # Missing token -> 401; wrong report's token -> 403
    assert client.get(f"/api/reports/{lost_id}/timeline").status_code == 401
    assert (
        client.get(
            f"/api/reports/{lost_id}/timeline",
            headers={"X-Report-Token": found_token},
        ).status_code
        == 403
    )

    # Verify + Handover
    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    ).json()
    client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": found_token},
        json={"pin": v_res["handover_pin"]},
    )

    tl = client.get(
        f"/api/reports/{lost_id}/timeline",
        headers={"X-Report-Token": lost_token},
    )
    assert tl.status_code == 200
    steps = [ev["step"] for ev in tl.json()]
    for expected_step in (
        "reported",
        "ai_extracted",
        "candidates_found",
        "match_scored",
        "notified",
        "verification_started",
        "verification_passed",
        "handover_code_issued",
        "recovered",
    ):
        assert expected_step in steps


def test_public_browse_never_leaks_private_fields_and_validates_pagination(client: TestClient):
    secret = "SecretInsidePocket99"
    client.post(
        "/api/reports",
        data={**_report_form("found", -1), "private_detail": secret},
        files={"image": ("found.png", _make_png(), "image/png")},
    )

    res = client.get("/api/browse?kind=found&category=electronics&q=Sony&city=Central&page=1&page_size=10")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert set(item.keys()) == {
        "id",
        "kind",
        "category",
        "short_summary",
        "place",
        "city",
        "location_label",
        "occurred_at",
        "has_image",
        "thumbnail_url",
        "is_sample",
        "status",
    }
    assert item["has_image"] is True
    assert secret not in res.text
    assert "priya@example.com" not in res.text
    assert "Priya" not in res.text

    # Pagination & bad params rejected
    assert client.get("/api/browse?page_size=25").status_code == 422
    assert client.get("/api/browse?page=0").status_code == 422
    assert client.get("/api/browse?kind=invalid").status_code == 422


def test_stats_endpoint_returns_counts(client: TestClient):
    r_lost = client.post("/api/reports", data=_report_form("lost", -3)).json()
    r_found = client.post(
        "/api/reports",
        data={**_report_form("found", -1), "private_detail": "yellow star sticker"},
    ).json()
    match_id = client.get("/api/matches").json()[0]["id"]
    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": r_lost["report_token"]},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    ).json()
    client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": r_found["report_token"]},
        json={"pin": v_res["handover_pin"]},
    )

    stats = client.get("/api/stats")
    assert stats.status_code == 200
    assert stats.json() == {
        "reports_count": 2,
        "matches_count": 1,
        "recovered_count": 1,
    }


def test_handover_pin_lockout_and_only_finder_may_confirm(client: TestClient):
    r_lost = client.post("/api/reports", data=_report_form("lost", -3)).json()
    r_found = client.post(
        "/api/reports",
        data={**_report_form("found", -1), "private_detail": "yellow star sticker"},
    ).json()
    match_id = client.get("/api/matches").json()[0]["id"]

    # Old direct /recover endpoint removed -> 404
    assert client.post(f"/api/matches/{match_id}/recover").status_code == 404

    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": r_lost["report_token"]},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    ).json()
    pin = v_res["handover_pin"]

    # Lost-report owner cannot confirm handover -> 403
    assert (
        client.post(
            f"/api/matches/{match_id}/handover",
            headers={"X-Report-Token": r_lost["report_token"]},
            json={"pin": pin},
        ).status_code
        == 403
    )

    # 5 wrong PIN attempts -> 400 x 4 then 403 lockout on 5th
    wrong_pin = "000000" if pin != "000000" else "999999"
    for idx in range(1, 6):
        res = client.post(
            f"/api/matches/{match_id}/handover",
            headers={"X-Report-Token": r_found["report_token"]},
            json={"pin": wrong_pin},
        )
        assert res.status_code == (403 if idx == 5 else 400)

    # 6th attempt with correct PIN is still locked -> 403
    locked_res = client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": r_found["report_token"]},
        json={"pin": pin},
    )
    assert locked_res.status_code == 403
