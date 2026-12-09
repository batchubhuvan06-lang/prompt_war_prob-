"""API integration tests for tokens, validation, privacy, verification, notifications, and recovery."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import sqlite3
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.models import VerificationGradeResult, VerificationQuestionItem
from app.services.gemini import ResilientGeminiClient
from tests.conftest import MockGeminiClient


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (1200, 900)) -> bytes:
    buf = BytesIO()
    img = Image.new("RGB", size, color=(20, 80, 160))
    img.save(buf, format=fmt)
    return buf.getvalue()


def _base_form(
    kind: str = "lost",
    category: str = "electronics",
    occurred_offset_hours: int = 0,
) -> dict[str, str]:
    ts = (datetime.now(timezone.utc) + timedelta(hours=occurred_offset_hours)).isoformat()
    return {
        "kind": kind,
        "category": category,
        "reporter_name": "Alice" if kind == "lost" else "Bob",
        "reporter_contact": "alice@example.com" if kind == "lost" else "bob@example.com",
        "description": "Black Sony wireless headphones in a gray case",
        "location_label": "Central Library",
        "lat": "37.7790",
        "lng": "-122.4150",
        "occurred_at": ts,
    }


def _create_pair(client: TestClient, private_detail: str = "yellow star sticker"):
    r_lost = client.post("/api/reports", data=_base_form("lost", "electronics", -4))
    assert r_lost.status_code == 201
    lost_token = r_lost.json()["report_token"]

    r_found = client.post(
        "/api/reports",
        data={
            **_base_form("found", "electronics", -1),
            "private_detail": private_detail,
        },
    )
    assert r_found.status_code == 201
    found_token = r_found.json()["report_token"]
    match_id = client.get("/api/matches").json()[0]["id"]
    return lost_token, found_token, match_id


def test_match_threshold_filters_low_scores(test_settings: Settings):
    low_mock = MockGeminiClient(match_score=45)
    app = create_app(settings=test_settings, gemini_client=low_mock)
    with TestClient(app) as client:
        r1 = client.post("/api/reports", data=_base_form("lost", "electronics", -3))
        assert r1.status_code == 201
        r2 = client.post(
            "/api/reports",
            data={**_base_form("found", "electronics", -1), "private_detail": "yellow star sticker"},
        )
        assert r2.status_code == 201
        assert r2.json()["matches_found"] == 0
        assert client.get("/api/matches").json() == []


def test_input_validation_rejects_bad_data(client: TestClient):
    bad = _base_form("lost")
    bad["lat"] = "190.0"
    assert client.post("/api/reports", data=bad).status_code == 422

    bad2 = _base_form("invalid_kind")
    assert client.post("/api/reports", data=bad2).status_code == 422

    bad3 = _base_form("lost", category="spaceships")
    assert client.post("/api/reports", data=bad3).status_code == 422


def test_image_validation_type_and_size(client: TestClient, test_settings: Settings):
    res_bad_type = client.post(
        "/api/reports",
        data=_base_form("lost"),
        files={"image": ("note.txt", b"not an image", "text/plain")},
    )
    assert res_bad_type.status_code == 400

    oversized = b"x" * (2 * 1024 * 1024 + 10)
    res_big = client.post(
        "/api/reports",
        data=_base_form("lost"),
        files={"image": ("huge.png", oversized, "image/png")},
    )
    assert res_big.status_code == 413

    valid_png = _make_image_bytes("PNG", (1200, 900))
    res_ok = client.post(
        "/api/reports",
        data=_base_form("lost"),
        files={"image": ("photo.png", valid_png, "image/png")},
    )
    assert res_ok.status_code == 201
    image_url = res_ok.json()["report"]["image_url"]
    assert image_url is not None
    saved_file = Path(test_settings.upload_dir) / image_url.split("/")[-1]
    with Image.open(saved_file) as saved_img:
        assert max(saved_img.size) <= 768


def test_token_hashed_in_db_and_private_detail_never_leaked(
    client: TestClient, test_settings: Settings
):
    secret = "SecretStickerXYZ99"
    lost_token, found_token, match_id = _create_pair(client, private_detail=secret)

    # Raw tokens must NOT be stored in SQLite
    with sqlite3.connect(test_settings.db_path) as conn:
        hashes = [row[0] for row in conn.execute("SELECT token_hash FROM reports").fetchall()]
    assert lost_token not in hashes
    assert found_token not in hashes

    reports_text = client.get("/api/reports").text
    matches_text = client.get("/api/matches").text
    questions_res = client.get(f"/api/matches/{match_id}/questions")
    assert questions_res.status_code == 200
    assert secret not in reports_text
    assert secret not in matches_text
    assert secret not in questions_res.text
    assert "expected_answer" not in questions_res.text


def test_questions_generated_once_and_only_lost_owner_may_verify(
    client: TestClient, mock_gemini: MockGeminiClient
):
    lost_token, found_token, match_id = _create_pair(client, "yellow star sticker")

    # Fetching questions twice only calls generate_questions once
    q1 = client.get(f"/api/matches/{match_id}/questions")
    q2 = client.get(f"/api/matches/{match_id}/questions")
    assert q1.status_code == 200
    assert q2.json()["questions"] == q1.json()["questions"]
    assert mock_gemini.question_calls == 1

    # Missing token -> 401
    assert (
        client.post(
            f"/api/matches/{match_id}/verify",
            json={"answers": ["yellow star sticker", "Sony", "black"]},
        ).status_code
        == 401
    )

    # Found-report owner cannot verify -> 403
    assert (
        client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": found_token},
            json={"answers": ["yellow star sticker", "Sony", "black"]},
        ).status_code
        == 403
    )

    # Lost-report owner succeeds -> 200
    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    )
    assert v_res.status_code == 200
    body = v_res.json()
    assert set(body.keys()) == {"passed", "attempts_remaining", "locked", "handover_pin"}
    assert body["passed"] is True
    assert body["locked"] is False
    assert body["handover_pin"] is not None and len(body["handover_pin"]) == 6

    # Cannot verify again once verified -> 409
    again = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    )
    assert again.status_code == 409


def test_verification_fail_closed_when_gemini_unavailable(test_settings: Settings):
    resilient = ResilientGeminiClient(primary=None)
    app = create_app(settings=test_settings, gemini_client=resilient)
    with TestClient(app) as client:
        lost_token, _, match_id = _create_pair(client, "yellow star sticker")
        res = client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["yellow star sticker"]},
        )
        assert res.status_code == 503
        assert "try again later" in res.json()["detail"].lower()


def test_verification_lockout_persists_across_restart(
    test_settings: Settings, mock_gemini: MockGeminiClient
):
    app1 = create_app(settings=test_settings, gemini_client=mock_gemini)
    with TestClient(app1) as client1:
        lost_token, _, match_id = _create_pair(client1, "yellow star sticker")
        for attempt in range(1, 4):
            res = client1.post(
                f"/api/matches/{match_id}/verify",
                headers={"X-Report-Token": lost_token},
                json={"answers": ["wrong guess", "unknown", "red"]},
            )
            assert res.status_code == 200
            assert res.json()["passed"] is False
            assert res.json()["attempts_remaining"] == 3 - attempt
            assert res.json()["locked"] is (attempt == 3)

    # Simulate server restart by creating a new app pointing to the same SQLite DB
    app2 = create_app(settings=test_settings, gemini_client=mock_gemini)
    with TestClient(app2) as client2:
        locked_res = client2.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
        )
        assert locked_res.status_code == 403


def test_notifications_require_token_and_are_scoped(client: TestClient):
    lost_token, found_token, _ = _create_pair(client, "yellow star sticker")

    assert client.get("/api/notifications").status_code == 401
    assert (
        client.get("/api/notifications", headers={"X-Report-Token": "bad-token"}).status_code
        == 401
    )

    alice_notifs = client.get(
        "/api/notifications", headers={"X-Report-Token": lost_token}
    ).json()
    bob_notifs = client.get(
        "/api/notifications", headers={"X-Report-Token": found_token}
    ).json()
    assert len(alice_notifs) == 1
    assert alice_notifs[0]["event_type"] == "new_match"
    assert len(bob_notifs) == 1
    assert bob_notifs[0]["event_type"] == "new_match"

    # Bob cannot mark Alice's notification as read
    alice_notif_id = alice_notifs[0]["id"]
    assert (
        client.post(
            f"/api/notifications/{alice_notif_id}/read",
            headers={"X-Report-Token": found_token},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/notifications/{alice_notif_id}/read",
            headers={"X-Report-Token": lost_token},
        ).status_code
        == 200
    )


def test_recovery_requires_token_verification_and_rejects_double_recovery(client: TestClient):
    lost_token, found_token, match_id = _create_pair(client, "yellow star sticker")

    # Missing token -> 401
    assert (
        client.post(f"/api/matches/{match_id}/handover", json={"pin": "123456"}).status_code
        == 401
    )
    # Unverified -> 403
    assert (
        client.post(
            f"/api/matches/{match_id}/handover",
            headers={"X-Report-Token": found_token},
            json={"pin": "123456"},
        ).status_code
        == 403
    )

    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["yellow star sticker", "yellow star sticker", "yellow star sticker"]},
    )
    pin = v_res.json()["handover_pin"]

    rec = client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": found_token},
        json={"pin": pin},
    )
    assert rec.status_code == 200
    assert rec.json()["status"] == "returned"

    # Double recovery -> 409 Conflict
    double_rec = client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": found_token},
        json={"pin": pin},
    )
    assert double_rec.status_code == 409


def test_x_forwarded_for_rate_limiting(test_settings: Settings, mock_gemini: MockGeminiClient):
    strict_settings = Settings(
        **{**test_settings.__dict__, "rate_limit_max_requests": 2, "rate_limit_window_seconds": 60}
    )
    app = create_app(settings=strict_settings, gemini_client=mock_gemini)
    with TestClient(app) as client:
        headers_ip1 = {"X-Forwarded-For": "203.0.113.10, 10.0.0.1"}
        headers_ip2 = {"X-Forwarded-For": "203.0.113.20"}
        f1 = _base_form("lost")
        f2 = {**_base_form("lost"), "description": "Silver Apple MacBook laptop charger with braided cord"}
        f3 = {**_base_form("lost"), "description": "White Nintendo Switch OLED console in carrying pouch"}
        assert client.post("/api/reports", data=f1, headers=headers_ip1).status_code == 201
        assert client.post("/api/reports", data=f2, headers=headers_ip1).status_code == 201
        # 3rd request from same X-Forwarded-For IP is rate-limited
        assert client.post("/api/reports", data=f3, headers=headers_ip1).status_code == 429
        # Different X-Forwarded-For IP still succeeds
        assert client.post("/api/reports", data=f3, headers=headers_ip2).status_code == 201


def test_end_to_end_api_flow(client: TestClient):
    lost_token, found_token, match_id = _create_pair(client, "rainbow lanyard inside")
    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["rainbow lanyard", "rainbow lanyard", "rainbow lanyard"]},
    )
    assert v_res.json()["passed"] is True
    pin = v_res.json()["handover_pin"]

    rec = client.post(
        f"/api/matches/{match_id}/handover",
        headers={"X-Report-Token": found_token},
        json={"pin": pin},
    )
    assert rec.json()["status"] == "returned"

    notifs = client.get(
        "/api/notifications", headers={"X-Report-Token": lost_token}
    ).json()
    event_types = {n["event_type"] for n in notifs}
    assert {"new_match", "verification_passed", "recovered"} <= event_types


def test_question_regeneration_rejects_public_attributes(test_settings: Settings):
    class PublicThenPrivateMock(MockGeminiClient):
        def generate_questions(self, found_item):
            if self.question_calls == 0:
                self.question_calls += 1
                # Restates public attributes (color/brand/location) -> must be rejected
                return [
                    VerificationQuestionItem(
                        question="What color is the item?",
                        expected_answer="black",
                        targets_private_detail=False,
                    ),
                    VerificationQuestionItem(
                        question="What brand is the item?",
                        expected_answer="Sony",
                        targets_private_detail=False,
                    ),
                    VerificationQuestionItem(
                        question="Where was it found?",
                        expected_answer="Central Library",
                        targets_private_detail=False,
                    ),
                ]
            return super().generate_questions(found_item)

    mock = PublicThenPrivateMock()
    app = create_app(settings=test_settings, gemini_client=mock)
    with TestClient(app) as client:
        _, _, match_id = _create_pair(client, "yellow star sticker")
        q_res = client.get(f"/api/matches/{match_id}/questions")
        assert q_res.status_code == 200
        assert mock.question_calls == 2
        qs_text = " ".join(q_res.json()["questions"]).lower()
        assert "color" not in qs_text
        assert "brand" not in qs_text


def test_invented_question_rejected_and_regenerated(test_settings: Settings):
    class InventedThenGroundedMock(MockGeminiClient):
        def generate_questions(self, found_item):
            if self.question_calls == 0:
                self.question_calls += 1
                # Expected answers invent facts not present in private_detail -> rejected
                return [
                    VerificationQuestionItem(
                        question="What keychain animal is attached?",
                        expected_answer="purple dragon keychain",
                        targets_private_detail=True,
                    ),
                    VerificationQuestionItem(
                        question="What engraving is on the clasp?",
                        expected_answer="mountain peak symbol",
                        targets_private_detail=True,
                    ),
                ]
            return super().generate_questions(found_item)

    mock = InventedThenGroundedMock()
    app = create_app(settings=test_settings, gemini_client=mock)
    with TestClient(app) as client:
        _, _, match_id = _create_pair(client, "yellow star sticker")
        q_res = client.get(f"/api/matches/{match_id}/questions")
        assert q_res.status_code == 200
        assert mock.question_calls == 2
        assert "keychain" not in " ".join(q_res.json()["questions"]).lower()


def test_partial_answers_fail(test_settings: Settings):
    class PartialMock(MockGeminiClient):
        def grade_answers(self, questions, answers, found_item):
            # Only 1 of 3 correct -> share 0.33 < 0.7 -> fails
            return VerificationGradeResult(
                question_correct=[True, False, False],
                confidence=0.95,
            )

    app = create_app(settings=test_settings, gemini_client=PartialMock())
    with TestClient(app) as client:
        lost_token, _, match_id = _create_pair(client, "yellow star sticker")
        res = client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["yellow star sticker", "wrong", "wrong"]},
        )
        assert res.status_code == 200
        assert res.json() == {
            "passed": False,
            "attempts_remaining": 2,
            "locked": False,
            "handover_pin": None,
        }


def test_two_question_set_one_wrong_fails(test_settings: Settings):
    class TwoQuestionMock(MockGeminiClient):
        def generate_questions(self, found_item):
            return [
                VerificationQuestionItem(
                    question="What sticker is inside the left earcup?",
                    expected_answer="yellow star sticker",
                    targets_private_detail=True,
                ),
                VerificationQuestionItem(
                    question="What cable is inside the mesh pocket?",
                    expected_answer="braided USB-C cable",
                    targets_private_detail=True,
                ),
            ]

        def grade_answers(self, questions, answers, found_item):
            # 1 of 2 correct (0.5 < 0.7) -> both must be correct -> fails
            return VerificationGradeResult(
                question_correct=[True, False],
                confidence=0.90,
            )

    app = create_app(settings=test_settings, gemini_client=TwoQuestionMock())
    with TestClient(app) as client:
        lost_token, _, match_id = _create_pair(
            client, "yellow star sticker and braided USB-C cable"
        )
        res = client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["yellow star sticker", "wrong"]},
        )
        assert res.status_code == 200
        assert res.json() == {
            "passed": False,
            "attempts_remaining": 2,
            "locked": False,
            "handover_pin": None,
        }


def test_wrong_private_answer_with_high_confidence_fails(test_settings: Settings):
    class HighConfWrongPrivateMock(MockGeminiClient):
        def grade_answers(self, questions, answers, found_item):
            # Model claims confidence=0.95 and 2/3 correct, but primary private question (0) is False
            return VerificationGradeResult(
                question_correct=[False, True, True],
                confidence=0.95,
            )

    app = create_app(settings=test_settings, gemini_client=HighConfWrongPrivateMock())
    with TestClient(app) as client:
        lost_token, _, match_id = _create_pair(client, "yellow star sticker")
        res = client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Report-Token": lost_token},
            json={"answers": ["wrong", "yellow star sticker", "yellow star sticker"]},
        )
        assert res.status_code == 200
        assert res.json() == {
            "passed": False,
            "attempts_remaining": 2,
            "locked": False,
            "handover_pin": None,
        }


def test_api_responses_contain_no_private_text_or_hints_on_pass_or_fail(client: TestClient):
    secret = "SecretHiddenToken42"
    lost_token, _, match_id = _create_pair(client, secret)

    fail_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": ["wrong", "wrong", "wrong"]},
    )
    assert fail_res.status_code == 200
    assert set(fail_res.json().keys()) == {"passed", "attempts_remaining", "locked", "handover_pin"}
    assert fail_res.json()["handover_pin"] is None
    assert secret not in fail_res.text
    assert "feedback" not in fail_res.text
    assert "confidence" not in fail_res.text

    pass_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Report-Token": lost_token},
        json={"answers": [secret, secret, secret]},
    )
    assert pass_res.status_code == 200
    assert set(pass_res.json().keys()) == {"passed", "attempts_remaining", "locked", "handover_pin"}
    assert secret not in pass_res.text
    assert "feedback" not in pass_res.text
    assert "confidence" not in pass_res.text


def test_security_headers_and_health(client: TestClient):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in res.headers
