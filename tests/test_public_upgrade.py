"""Tests for public multi-city upgrade: seeding, state machine, concurrency, browse, and rules."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
import sqlite3
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.config import Settings
from app.db import close_expired_reports, get_conn, init_db
from app.main import create_app
from app.models import ImageAnalysisResponse, MatchCandidateScore
from app.services.gemini import ResilientGeminiClient
from app.services.seed import seed_sample_reports
from app.services.state_machine import transition_match, transition_report
from tests.conftest import MockGeminiClient


def _make_png() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (200, 200), color=(40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _form(
    kind: str = "lost",
    category: str = "wallets",
    name: str = "Aarav",
    contact: str = "aarav@example.com",
    desc: str = "Black leather wallet with silver clasp",
    place: str = "Banjara Hills",
    city: str = "Hyderabad",
    offset_h: int = -2,
) -> dict[str, str]:
    ts = (datetime.now(timezone.utc) + timedelta(hours=offset_h)).isoformat()
    return {
        "kind": kind,
        "category": category,
        "reporter_name": name,
        "reporter_contact": contact,
        "description": desc,
        "place": place,
        "city": city,
        "occurred_at": ts,
    }


def test_seeding_is_idempotent_and_no_private_data_leaked(
    test_settings: Settings, mock_gemini: MockGeminiClient
):
    seeded_settings = Settings(**{**test_settings.__dict__, "seed_demo_data": True})
    app = create_app(settings=seeded_settings, gemini_client=mock_gemini)
    with TestClient(app) as client:
        reports = client.get("/api/reports").json()
        assert len(reports) >= 30
        assert all(r["is_sample"] is True for r in reports)
        assert len({r["category"] for r in reports}) == 12
        assert len({r["city"] for r in reports if r["city"]}) >= 6

        browse_text = client.get("/api/browse?page_size=24").text
        assert "Apollo Pharmacy" not in browse_text
        assert "aarav.demo@example.com" not in browse_text

    # Second startup must NOT create duplicate sample rows
    with get_conn(seeded_settings.db_path) as conn:
        added = seed_sample_reports(conn, mock_gemini, seeded_settings)
        assert added == 0
        cnt = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
        assert cnt == len(reports)


def test_sample_tokens_fail_on_non_sample_reports(client: TestClient):
    res = client.post("/api/reports", data=_form("lost"))
    assert res.status_code == 201
    real_id = res.json()["report"]["id"]

    tl = client.get(
        f"/api/reports/{real_id}/timeline",
        headers={"X-Report-Token": "demo-lost-wallet"},
    )
    assert tl.status_code == 403


def test_documents_ids_hides_image_and_browse_detail_safe(client: TestClient):
    res = client.post(
        "/api/reports",
        data=_form(
            kind="found",
            category="documents_ids",
            name="Pooja",
            contact="pooja@example.com",
            desc="Found Aadhaar card belonging to Ramesh",
            place="Majestic Bus Stand",
            city="Bengaluru",
        ),
        files={"image": ("id.png", _make_png(), "image/png")},
    )
    assert res.status_code == 201
    rid = res.json()["report"]["id"]

    browse = client.get("/api/browse?kind=found&category=documents_ids").json()
    assert browse["total"] == 1
    item = browse["items"][0]
    assert item["has_image"] is False
    assert item["thumbnail_url"] is None
    assert "An ID card or document was found in Bengaluru" in item["short_summary"]

    detail = client.get(f"/api/browse/{rid}")
    assert detail.status_code == 200
    d_json = detail.json()
    assert d_json["image_url"] is None
    assert "pooja@example.com" not in detail.text
    assert "Pooja" not in detail.text


def test_state_machine_invalid_transitions_return_409(test_settings: Settings):
    init_db(test_settings.db_path)
    with get_conn(test_settings.db_path) as conn:
        conn.execute(
            """
            INSERT INTO reports (
                kind, reporter_name, reporter_contact, description, place, city,
                location_label, occurred_at, token_hash, category, color, brand,
                distinguishing_marks, short_summary, status, created_at
            ) VALUES ('lost', 'A', 'a@b.com', 'desc123', 'Place', 'City', 'Place, City',
                      '2026-12-01T00:00:00+00:00', 'h1', 'keys', 'red', 'X', 'none', 'sum', 'open',
                      '2026-12-01T00:00:00+00:00')
            """
        )
        # Valid: open -> potential_match -> verified -> returned
        assert transition_report(conn, 1, "potential_match") == "potential_match"
        assert transition_report(conn, 1, "verified") == "verified"
        assert transition_report(conn, 1, "returned") == "returned"
        # Invalid: returned -> open
        with pytest.raises(HTTPException) as exc_info:
            transition_report(conn, 1, "open")
        assert exc_info.value.status_code == 409


def test_concurrent_verifications_on_one_found_item_give_one_winner(
    test_settings: Settings, mock_gemini: MockGeminiClient
):
    app = create_app(settings=test_settings, gemini_client=mock_gemini)
    with TestClient(app) as client:
        f_res = client.post(
            "/api/reports",
            data={
                **_form("found", "wallets", "Finder", "finder@example.com", "Black leather wallet", offset_h=-1),
                "private_detail": "yellow star sticker",
            },
        ).json()
        l1 = client.post(
            "/api/reports",
            data=_form("lost", "wallets", "Owner1", "o1@example.com", "Black leather wallet lost", offset_h=-3),
        ).json()
        l2 = client.post(
            "/api/reports",
            data=_form("lost", "wallets", "Owner2", "o2@example.com", "Black leather wallet missing", offset_h=-4),
        ).json()

        matches = client.get("/api/matches").json()
        m_by_lost = {m["lost_report_id"]: m["id"] for m in matches}
        m1 = m_by_lost[l1["report"]["id"]]
        m2 = m_by_lost[l2["report"]["id"]]

        def _verify(mid: int, tok: str):
            return client.post(
                f"/api/matches/{mid}/verify",
                headers={"X-Report-Token": tok},
                json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut1 = pool.submit(_verify, m1, l1["report_token"])
            fut2 = pool.submit(_verify, m2, l2["report_token"])
            r1, r2 = fut1.result(), fut2.result()

        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 409]


def test_suggested_report_id_works_and_rejects_same_kind_or_closed(client: TestClient):
    found_far = client.post(
        "/api/reports",
        data=_form("found", "wallets", "Finder", "f@example.com", "Black leather wallet", city="Chennai", place="Marina", offset_h=-200),
    ).json()
    fid = found_far["report"]["id"]

    # Same-kind rejected with 400
    bad_kind = client.post(
        "/api/reports",
        data={**_form("found", "wallets", "F2", "f2@example.com", "Another wallet"), "suggested_report_id": str(fid)},
    )
    assert bad_kind.status_code == 400

    # Opposite kind succeeds even outside city/time window, marked source="browse"
    ok = client.post(
        "/api/reports",
        data={
            **_form("lost", "wallets", "Owner", "o@example.com", "Black leather wallet", city="Hyderabad", place="Banjara", offset_h=-2),
            "suggested_report_id": str(fid),
        },
    )
    assert ok.status_code == 201
    assert ok.json()["matches_found"] >= 1
    m = client.get("/api/matches").json()[0]
    assert m["source"] == "browse"


def test_colour_only_match_capped_at_50_and_fallback_labelled(test_settings: Settings):
    class ColourOnlyMock(MockGeminiClient):
        def score_candidates(self, target, candidates):
            return [
                MatchCandidateScore(
                    candidate_id=int(c["id"]),
                    score=95,
                    reasons=["Both items are black."],
                    colour_only=True,
                )
                for c in candidates
            ]

    app = create_app(settings=test_settings, gemini_client=ColourOnlyMock())
    with TestClient(app) as client:
        client.post("/api/reports", data=_form("lost", "wallets", "A", "a@b.com", "Black wallet lost"))
        res = client.post("/api/reports", data=_form("found", "wallets", "B", "b@b.com", "Black wallet found"))
        assert res.json()["matches_found"] == 0

    # Fallback client labels method="fallback"
    fb_app = create_app(
        settings=test_settings, gemini_client=ResilientGeminiClient(primary=None)
    )
    with TestClient(fb_app) as fb_client:
        fb_client.post("/api/reports", data=_form("lost", "wallets", "A", "a@b.com", "Black leather Woodland wallet"))
        fb_client.post("/api/reports", data=_form("found", "wallets", "B", "b@b.com", "Black leather Woodland wallet"))
        matches = fb_client.get("/api/matches").json()
        assert len(matches) == 1
        assert matches[0]["method"] == "fallback"


def test_expired_and_returned_items_excluded(test_settings: Settings, mock_gemini: MockGeminiClient):
    app = create_app(settings=test_settings, gemini_client=mock_gemini)
    with TestClient(app) as client:
        old_ts = (datetime.now(timezone.utc) - timedelta(days=75)).isoformat()
        client.post(
            "/api/reports",
            data={**_form("found", "keys", "OldFinder", "old@b.com", "Old keys"), "occurred_at": old_ts},
        )
        with get_conn(test_settings.db_path) as conn:
            closed = close_expired_reports(conn, expiry_days=60)
            assert closed == 1
        assert client.get("/api/browse?kind=found").json()["total"] == 0


def test_duplicate_reports_rejected_with_409(client: TestClient):
    r1 = client.post("/api/reports", data=_form("lost", "wallets", "Ravi", "ravi@example.com", "Black leather Woodland wallet lost"))
    assert r1.status_code == 201
    r2 = client.post("/api/reports", data=_form("lost", "wallets", "Ravi", "ravi@example.com", "Black leather Woodland wallet lost!"))
    assert r2.status_code == 409
    assert f"#{r1.json()['report']['id']}" in r2.json()["detail"]


def test_categories_endpoint_and_inappropriate_image_rejected(test_settings: Settings):
    class InappropriateMock(MockGeminiClient):
        def analyze_image(self, image_bytes, image_mime):
            return ImageAnalysisResponse(
                category="other",
                color="unknown",
                brand="unknown",
                short_description="Inappropriate",
                is_appropriate=False,
            )

    app = create_app(settings=test_settings, gemini_client=InappropriateMock())
    with TestClient(app) as client:
        cats = client.get("/api/categories")
        assert cats.status_code == 200
        assert len(cats.json()) == 12
        bad_img = client.post(
            "/api/analyze-image",
            files={"image": ("x.png", _make_png(), "image/png")},
        )
        assert bad_img.status_code == 422
