"""Pydantic v2 request, response, and domain models with strict validation."""

from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

ReportKind = Literal["lost", "found"]
ItemCategory = Literal[
    "phones",
    "wallets",
    "keys",
    "bags",
    "electronics",
    "jewellery_watches",
    "glasses",
    "documents_ids",
    "clothing",
    "toys_kids",
    "umbrellas_bottles",
    "other",
]
MatchStatus = Literal[
    "suggested",
    "verification_pending",
    "verified",
    "locked",
    "handover_pending",
    "returned",
    "rejected",
    "on_hold",
]
ReportStatus = Literal[
    "open",
    "potential_match",
    "verification_pending",
    "verified",
    "handover_pending",
    "returned",
    "closed",
]

CATEGORY_CATALOG: tuple[dict[str, str], ...] = (
    {"id": "phones", "emoji": "📱", "label": "Phones"},
    {"id": "wallets", "emoji": "👛", "label": "Wallets"},
    {"id": "keys", "emoji": "🔑", "label": "Keys"},
    {"id": "bags", "emoji": "🎒", "label": "Bags"},
    {"id": "electronics", "emoji": "🎧", "label": "Electronics"},
    {"id": "jewellery_watches", "emoji": "⌚", "label": "Jewellery & Watches"},
    {"id": "glasses", "emoji": "👓", "label": "Glasses"},
    {"id": "documents_ids", "emoji": "🪪", "label": "Documents & IDs"},
    {"id": "clothing", "emoji": "🧥", "label": "Clothing"},
    {"id": "toys_kids", "emoji": "🧸", "label": "Toys & Kids"},
    {"id": "umbrellas_bottles", "emoji": "☂️", "label": "Umbrellas & Bottles"},
    {"id": "other", "emoji": "📦", "label": "Other"},
)

CATEGORIES: tuple[str, ...] = tuple(item["id"] for item in CATEGORY_CATALOG)


class CategoryInfo(BaseModel):
    """Public category metadata."""

    id: ItemCategory
    emoji: str
    label: str


class ReportCreate(BaseModel):
    """Validated input for creating a lost or found item report."""

    kind: ReportKind
    category: ItemCategory
    reporter_name: str = Field(min_length=1, max_length=80)
    reporter_contact: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=5, max_length=1000)
    place: str = Field(min_length=2, max_length=160)
    city: str | None = Field(default=None, max_length=80)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    occurred_at: datetime
    private_detail: str | None = Field(default=None, max_length=500)
    suggested_report_id: int | None = Field(default=None, ge=1)

    @field_validator("reporter_name", "reporter_contact", "description", "place")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("city", "private_detail")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("occurred_at")
    @classmethod
    def normalize_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_coord_pair(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Both lat and lng must be provided together.")
        return self


class ExtractedAttributes(BaseModel):
    """Structured English attributes normalized from any-language input."""

    color: str = Field(default="unknown", max_length=40)
    brand: str = Field(default="unknown", max_length=60)
    distinguishing_marks: str = Field(default="none", max_length=200)
    short_summary: str = Field(default="", max_length=200)


class ImageAnalysisResponse(BaseModel):
    """Structured response from standalone image analysis."""

    category: ItemCategory = "other"
    color: str = Field(default="unknown", max_length=40)
    brand: str = Field(default="unknown", max_length=60)
    short_description: str = Field(default="", max_length=300)
    image_quality: Literal["good", "blurry", "unclear"] = "good"
    contains_reported_item: bool = True
    confidence: Literal["low", "medium", "high"] = "high"
    is_appropriate: bool = True


class ReportPublic(BaseModel):
    """Public report representation (never exposes private_detail or token_hash)."""

    id: int
    kind: ReportKind
    reporter_name: str
    description: str
    place: str
    location_label: str
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    occurred_at: str
    category: str
    color: str
    brand: str
    distinguishing_marks: str
    short_summary: str
    image_url: str | None = None
    is_sample: bool = False
    status: ReportStatus
    created_at: str


class ReportCreateResponse(BaseModel):
    """Response returned after creating a report, including the one-time secret token."""

    report: ReportPublic
    report_token: str
    matches_found: int


class MatchCandidateScore(BaseModel):
    """AI or fallback score for a single candidate report."""

    candidate_id: int
    score: int = Field(ge=0, le=100)
    reasons: list[str] = Field(min_length=1, max_length=5)
    colour_only: bool = False
    category_only: bool = False


class MatchScoreBatch(BaseModel):
    """Structured batch response for candidate scoring."""

    results: list[MatchCandidateScore]


class ImageCompareScore(BaseModel):
    """AI image similarity score for a single candidate."""

    candidate_id: int
    image_score: int = Field(ge=0, le=100)


class ImageCompareBatch(BaseModel):
    """Structured batch response for thumbnail image comparison."""

    results: list[ImageCompareScore]


class MatchPublic(BaseModel):
    """Public match representation with component score breakdown."""

    id: int
    lost_report_id: int
    found_report_id: int
    score: int
    text_score: int = 0
    image_score: int | None = None
    time_score: int = 0
    location_score: int = 0
    reason: str
    reasons: list[str] = Field(default_factory=list)
    method: Literal["ai", "fallback"] = "ai"
    source: Literal["auto", "browse"] = "auto"
    status: MatchStatus
    attempts_used: int
    max_attempts: int
    created_at: str
    lost_summary: str
    found_summary: str
    lost_location: str
    found_location: str
    lost_reporter_name: str
    found_reporter_name: str
    lost_image_url: str | None = None
    found_image_url: str | None = None
    is_sample: bool = False


class VerificationQuestionItem(BaseModel):
    """Internal question + expected answer pair (never returned in API responses)."""

    question: str = Field(min_length=5, max_length=240)
    expected_answer: str = Field(min_length=1, max_length=240)
    targets_private_detail: bool = True


class VerificationQuestionBatch(BaseModel):
    """Structured 1-to-3 question output from Gemini."""

    questions: list[VerificationQuestionItem] = Field(min_length=1, max_length=3)


class VerificationQuestionsResponse(BaseModel):
    """Public verification questions returned to the claimant (no answers)."""

    match_id: int
    status: MatchStatus
    attempts_used: int
    max_attempts: int
    questions: list[str]


class VerificationSubmitRequest(BaseModel):
    """Claimant answers submitted for ownership verification."""

    claimant_name: str | None = Field(default=None, max_length=80)
    answers: list[str] = Field(min_length=1, max_length=3)

    @field_validator("answers")
    @classmethod
    def clean_answers(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for ans in values:
            text = ans.strip()
            if not text or len(text) > 300:
                raise ValueError("Each answer must be between 1 and 300 characters.")
            cleaned.append(text)
        return cleaned


class VerificationGradeResult(BaseModel):
    """Structured internal grading output from Gemini (never returned directly)."""

    question_correct: list[bool] = Field(min_length=1, max_length=3)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class VerificationResultResponse(BaseModel):
    """Public verification attempt outcome (includes one-time handover PIN only on pass)."""

    passed: bool
    attempts_remaining: int
    locked: bool
    handover_pin: str | None = None


class HandoverConfirmRequest(BaseModel):
    """6-digit handover PIN submitted by the finder to complete recovery."""

    pin: str = Field(pattern=r"^\d{6}$")


class RecoveryResponse(BaseModel):
    """Handover instructions returned after successful PIN confirmation."""

    match_id: int
    status: MatchStatus
    handover_instructions: str
    finder_name: str
    finder_contact: str
    owner_name: str
    owner_contact: str


class NotificationPublic(BaseModel):
    """In-app notification."""

    id: int
    report_id: int
    recipient_name: str
    match_id: int | None = None
    event_type: str
    message: str
    is_read: bool
    created_at: str


class TimelineEventPublic(BaseModel):
    """Agent workflow event for a report timeline."""

    id: int
    report_id: int
    step: str
    detail: str
    created_at: str


class BrowseItemPublic(BaseModel):
    """Privacy-safe public browse listing (no names, contacts, or private details)."""

    id: int
    kind: ReportKind
    category: str
    short_summary: str
    place: str
    city: str | None = None
    location_label: str
    occurred_at: str
    has_image: bool
    thumbnail_url: str | None = None
    is_sample: bool = False
    status: ReportStatus


class BrowseDetailPublic(BaseModel):
    """Privacy-safe public item detail view."""

    id: int
    kind: ReportKind
    category: str
    title: str
    short_summary: str
    city: str | None = None
    place: str
    occurred_at: str
    image_url: str | None = None
    is_sample: bool = False
    status: ReportStatus


class BrowseResponse(BaseModel):
    """Paginated public browse response."""

    items: list[BrowseItemPublic]
    page: int
    page_size: int
    total: int


class StatsResponse(BaseModel):
    """Aggregate platform statistics."""

    reports_count: int
    matches_count: int
    recovered_count: int
