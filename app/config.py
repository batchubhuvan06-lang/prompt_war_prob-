"""Application configuration loaded exclusively from environment variables."""

from dataclasses import dataclass
import os
import tempfile


def _parse_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


DEFAULT_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
)


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings for Lost & Found Detective."""

    gemini_api_key: str
    gemini_model: str
    gemini_fallback_models: tuple[str, ...]
    db_path: str
    upload_dir: str
    cors_origins: list[str]
    rate_limit_max_requests: int
    rate_limit_window_seconds: int
    gemini_timeout_seconds: float
    match_distance_km: float
    match_score_threshold: int
    match_high_threshold: int
    verification_pass_threshold: float
    max_verification_attempts: int
    report_expiry_days: int
    seed_demo_data: bool

    def __post_init__(self) -> None:
        if self.rate_limit_max_requests < 1:
            raise ValueError("rate_limit_max_requests must be >= 1.")
        if self.rate_limit_window_seconds < 1:
            raise ValueError("rate_limit_window_seconds must be >= 1.")
        if self.gemini_timeout_seconds <= 0:
            raise ValueError("gemini_timeout_seconds must be > 0.")
        if self.match_distance_km <= 0:
            raise ValueError("match_distance_km must be > 0.")
        if not (0 <= self.match_score_threshold <= 100):
            raise ValueError("match_score_threshold must be between 0 and 100.")
        if not (0 <= self.match_high_threshold <= 100):
            raise ValueError("match_high_threshold must be between 0 and 100.")
        if not (0.0 < self.verification_pass_threshold <= 1.0):
            raise ValueError("verification_pass_threshold must be in (0.0, 1.0].")
        if self.max_verification_attempts < 1:
            raise ValueError("max_verification_attempts must be >= 1.")
        if self.report_expiry_days < 1:
            raise ValueError("report_expiry_days must be >= 1.")


def get_settings() -> Settings:
    """Read settings from environment variables with safe defaults."""
    default_tmp = tempfile.gettempdir()
    primary_model = (
        os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    )
    fallback_list = tuple(dict.fromkeys([primary_model, *DEFAULT_GEMINI_MODELS]))
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=primary_model,
        gemini_fallback_models=fallback_list,
        db_path=os.getenv("DB_PATH", os.path.join(default_tmp, "lost_and_found.db")),
        upload_dir=os.getenv(
            "UPLOAD_DIR", os.path.join(default_tmp, "lost_and_found_uploads")
        ),
        cors_origins=_parse_csv(
            os.getenv(
                "CORS_ORIGINS",
                "http://localhost:8080,http://127.0.0.1:8080,http://localhost:8000,http://127.0.0.1:8000",
            )
        ),
        rate_limit_max_requests=int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "30")),
        rate_limit_window_seconds=int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")),
        gemini_timeout_seconds=float(os.getenv("GEMINI_TIMEOUT_SECONDS", "20.0")),
        match_distance_km=float(os.getenv("MATCH_DISTANCE_KM", "5.0")),
        match_score_threshold=int(os.getenv("MATCH_SCORE_THRESHOLD", "60")),
        match_high_threshold=int(os.getenv("MATCH_HIGH_THRESHOLD", "80")),
        verification_pass_threshold=float(
            os.getenv("VERIFICATION_PASS_THRESHOLD", "0.7")
        ),
        max_verification_attempts=int(os.getenv("MAX_VERIFICATION_ATTEMPTS", "3")),
        report_expiry_days=int(os.getenv("REPORT_EXPIRY_DAYS", "60")),
        seed_demo_data=os.getenv("SEED_DEMO_DATA", "true").lower() == "true",
    )
