"""Pytest fixtures with isolated temp SQLite DB and mocked GeminiClient."""

from pathlib import Path
from typing import Any
from fastapi.testclient import TestClient
import pytest

from app.config import DEFAULT_GEMINI_MODELS, Settings
from app.main import create_app
from app.models import (
    ExtractedAttributes,
    ImageAnalysisResponse,
    ImageCompareScore,
    MatchCandidateScore,
    VerificationGradeResult,
    VerificationQuestionItem,
)


class MockGeminiClient:
    """Deterministic mock implementing the GeminiClient interface."""

    def __init__(self, match_score: int = 85) -> None:
        self.match_score = match_score
        self.question_calls = 0

    def extract_attributes(
        self,
        description: str,
        location_label: str,
        image_bytes: bytes | None = None,
        image_mime: str | None = None,
    ) -> ExtractedAttributes:
        lower = description.lower()
        return ExtractedAttributes(
            color="black" if "black" in lower else "brown",
            brand="Sony" if "sony" in lower else "Generic",
            distinguishing_marks="scratch on corner",
            short_summary=description[:80],
        )

    def score_candidates(
        self, target: dict[str, Any], candidates: list[dict[str, Any]]
    ) -> list[MatchCandidateScore]:
        return [
            MatchCandidateScore(
                candidate_id=int(c["id"]),
                score=self.match_score,
                reasons=["Mocked AI match based on item attributes and proximity."],
            )
            for c in candidates
        ]

    def generate_questions(
        self, found_item: dict[str, Any]
    ) -> list[VerificationQuestionItem]:
        self.question_calls += 1
        secret = found_item.get("private_detail") or "blue sticker"
        return [
            VerificationQuestionItem(
                question="What hidden sticker or marking is inside the item?",
                expected_answer=secret,
                targets_private_detail=True,
            ),
            VerificationQuestionItem(
                question="What extra item or cable was tucked inside the pouch?",
                expected_answer=secret,
                targets_private_detail=True,
            ),
            VerificationQuestionItem(
                question="Describe one unmentioned personalizing detail on the interior.",
                expected_answer=secret,
                targets_private_detail=False,
            ),
        ]

    def grade_answers(
        self,
        questions: list[VerificationQuestionItem],
        answers: list[str],
        found_item: dict[str, Any],
    ) -> VerificationGradeResult:
        secret = (found_item.get("private_detail") or "").lower()
        secret_tokens = [tok for tok in secret.split() if len(tok) > 3]
        per_q = [
            bool(secret_tokens and any(tok in ans.lower() for tok in secret_tokens))
            for ans in answers
        ]
        return VerificationGradeResult(question_correct=per_q)

    def analyze_image(
        self, image_bytes: bytes, image_mime: str
    ) -> ImageAnalysisResponse:
        return ImageAnalysisResponse(
            category="electronics",
            color="black",
            brand="Sony",
            short_description="Black wireless over-ear headphones",
        )

    def compare_images(
        self,
        target_thumb: tuple[bytes, str],
        candidate_thumbs: list[tuple[int, bytes, str]],
    ) -> list[ImageCompareScore]:
        return [
            ImageCompareScore(candidate_id=cand_id, image_score=90)
            for cand_id, _, _ in candidate_thumbs
        ]


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        gemini_api_key="",
        gemini_model="gemini-3.8-flash",
        gemini_fallback_models=DEFAULT_GEMINI_MODELS,
        db_path=str(tmp_path / "test_lf.db"),
        upload_dir=str(tmp_path / "uploads"),
        cors_origins=["http://localhost:8080"],
        rate_limit_max_requests=100,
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


@pytest.fixture()
def mock_gemini() -> MockGeminiClient:
    return MockGeminiClient()


@pytest.fixture()
def client(test_settings: Settings, mock_gemini: MockGeminiClient):
    app = create_app(settings=test_settings, gemini_client=mock_gemini)
    with TestClient(app) as test_client:
        yield test_client
