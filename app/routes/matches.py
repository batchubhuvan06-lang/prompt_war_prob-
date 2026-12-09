"""Routes for viewing matches, verifying ownership, and 6-digit PIN handover."""

from typing import Annotated
from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app.config import Settings
from app.db import get_conn, list_matches
from app.models import (
    HandoverConfirmRequest,
    MatchPublic,
    RecoveryResponse,
    VerificationQuestionsResponse,
    VerificationResultResponse,
    VerificationSubmitRequest,
)
from app.services.rate_limit import rate_limit_dependency
from app.services.verification import (
    confirm_handover_pin,
    get_or_create_questions,
    submit_verification_answers,
)

router = APIRouter(prefix="/api/matches", tags=["matches"])


@router.get("", response_model=list[MatchPublic])
def get_matches(
    request: Request, reporter_name: str | None = None
) -> list[MatchPublic]:
    """List potential and verified matches with component score breakdown."""
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        return list_matches(
            conn,
            max_attempts=settings.max_verification_attempts,
            reporter_name=reporter_name,
        )


@router.get("/{match_id}/questions", response_model=VerificationQuestionsResponse)
def get_verification_questions(
    request: Request, match_id: int
) -> VerificationQuestionsResponse:
    """Fetch or generate 1-3 ownership verification questions (generated once per match)."""
    settings: Settings = request.app.state.settings
    gemini = request.app.state.gemini
    with get_conn(settings.db_path) as conn:
        return get_or_create_questions(
            conn, match_id, gemini, settings.max_verification_attempts
        )


@router.post(
    "/{match_id}/verify",
    response_model=VerificationResultResponse,
    dependencies=[Depends(rate_limit_dependency("verify_write"))],
)
def verify_match(
    request: Request,
    match_id: int,
    body: VerificationSubmitRequest,
    x_report_token: Annotated[str | None, Header(alias="X-Report-Token")] = None,
) -> VerificationResultResponse:
    """Submit ownership answers (requires lost-report owner's X-Report-Token)."""
    if not x_report_token or not x_report_token.strip():
        raise HTTPException(status_code=401, detail="X-Report-Token header is required.")

    settings: Settings = request.app.state.settings
    gemini = request.app.state.gemini
    with get_conn(settings.db_path) as conn:
        return submit_verification_answers(
            conn, match_id, x_report_token.strip(), body, gemini, settings
        )


@router.post(
    "/{match_id}/handover",
    response_model=RecoveryResponse,
    dependencies=[Depends(rate_limit_dependency("handover_write"))],
)
def confirm_handover(
    request: Request,
    match_id: int,
    body: HandoverConfirmRequest,
    x_report_token: Annotated[str | None, Header(alias="X-Report-Token")] = None,
) -> RecoveryResponse:
    """Confirm 6-digit handover PIN (finder only) and mark both reports recovered."""
    if not x_report_token or not x_report_token.strip():
        raise HTTPException(status_code=401, detail="X-Report-Token header is required.")

    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        return confirm_handover_pin(
            conn, match_id, x_report_token.strip(), body.pin
        )
