"""Ownership verification and atomic 6-digit PIN handover agent."""

import hmac
import re
import secrets
import sqlite3
from typing import Any
from fastapi import HTTPException

from app.config import Settings
from app.db import (
    get_match_context,
    get_verification_challenge,
    hash_token,
    insert_notification,
    record_event,
    save_verification_challenge,
    set_handover_pin_hash,
    update_handover_attempt,
    update_match_attempts,
)
from app.models import (
    RecoveryResponse,
    VerificationQuestionItem,
    VerificationQuestionsResponse,
    VerificationResultResponse,
    VerificationSubmitRequest,
)
from app.services.gemini import (
    FallbackGeminiClient,
    GeminiClient,
    VerificationUnavailableError,
)
from app.services.notifications import notify_both_parties
from app.services.state_machine import transition_match, transition_report

_MAX_QUESTION_GEN_ATTEMPTS = 3
MAX_HANDOVER_PIN_ATTEMPTS = 5
_PUBLIC_ATTR_RE = re.compile(
    r"\b(color|colour|brand|make|manufacturer|category|location|where\s+(was|did)\b)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "inside",
        "item",
        "none",
    }
)


def _meaningful_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }


def _found_item_dict(ctx: sqlite3.Row) -> dict[str, Any]:
    return {
        "category": ctx["found_category"],
        "color": ctx["found_color"],
        "brand": ctx["found_brand"],
        "location_label": ctx["found_location"],
        "distinguishing_marks": ctx["found_distinguishing_marks"],
        "description": ctx["found_description"],
        "private_detail": ctx["found_private_detail"],
    }


def _questions_are_valid(
    questions: list[VerificationQuestionItem], found_item: dict[str, Any]
) -> bool:
    """Reject questions that restate public attributes or invent ungrounded expected_answers."""
    if not (1 <= len(questions) <= 3):
        return False
    if not any(q.targets_private_detail for q in questions):
        return False

    public_values = [
        str(found_item.get("color") or "").strip().lower(),
        str(found_item.get("brand") or "").strip().lower(),
        str(found_item.get("category") or "").strip().lower(),
        str(found_item.get("location_label") or "").strip().lower(),
    ]
    source_text = " ".join(
        filter(
            None,
            [
                str(found_item.get("private_detail") or ""),
                str(found_item.get("distinguishing_marks") or ""),
            ],
        )
    )
    source_tokens = _meaningful_tokens(source_text)

    for q in questions:
        if _PUBLIC_ATTR_RE.search(q.question):
            return False
        q_lower = q.question.lower()
        for val in public_values:
            if val and val not in ("unknown", "other", "none") and len(val) >= 3 and val in q_lower:
                return False

        ans_tokens = _meaningful_tokens(q.expected_answer)
        if source_tokens and ans_tokens:
            overlap = len(ans_tokens & source_tokens) / len(ans_tokens)
            if overlap < 0.5:
                return False
    return True


def _generate_non_public_questions(
    gemini: GeminiClient, found_item: dict[str, Any]
) -> list[VerificationQuestionItem]:
    """Generate 1-3 grounded non-public questions, regenerating if invalid."""
    for _ in range(_MAX_QUESTION_GEN_ATTEMPTS):
        candidate = gemini.generate_questions(found_item)
        if _questions_are_valid(candidate, found_item):
            return candidate
    return FallbackGeminiClient().generate_questions(found_item)


def _ensure_questions_exist(
    conn: sqlite3.Connection,
    match_id: int,
    ctx: sqlite3.Row,
    gemini: GeminiClient,
) -> list[VerificationQuestionItem]:
    """Fetch existing verification questions or generate and persist them once."""
    questions = get_verification_challenge(conn, match_id)
    if questions is not None:
        return questions

    questions = _generate_non_public_questions(gemini, _found_item_dict(ctx))
    save_verification_challenge(conn, match_id, questions)
    if ctx["match_status"] == "suggested":
        transition_match(conn, match_id, "verification_pending")
    record_event(
        conn,
        int(ctx["lost_report_id"]),
        "verification_started",
        f"Generated {len(questions)} verification question(s) for match #{match_id}.",
    )
    return questions


def get_or_create_questions(
    conn: sqlite3.Connection,
    match_id: int,
    gemini: GeminiClient,
    max_attempts: int,
) -> VerificationQuestionsResponse:
    """Return 1-3 ownership verification questions (generated once per match, never regenerated)."""
    ctx = get_match_context(conn, match_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Match not found.")

    questions = _ensure_questions_exist(conn, match_id, ctx, gemini)
    updated = get_match_context(conn, match_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Match not found.")
    return VerificationQuestionsResponse(
        match_id=match_id,
        status=updated["match_status"],
        attempts_used=updated["attempts_used"],
        max_attempts=max_attempts,
        questions=[q.question for q in questions],
    )


def _assert_token_allowed(provided_token: str, expected_hash: str, is_sample: int) -> None:
    if provided_token.startswith("demo-") and not is_sample:
        raise HTTPException(
            status_code=403,
            detail="Demo sample tokens may only be used on sample reports.",
        )
    if not hmac.compare_digest(hash_token(provided_token), expected_hash):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission for this action.",
        )


def _handle_verification_pass(
    conn: sqlite3.Connection,
    match_id: int,
    ctx: sqlite3.Row,
    new_attempts: int,
    attempts_remaining: int,
    claimant_label: str,
) -> VerificationResultResponse:
    """Atomically claim found item, issue handover PIN, and hold competing matches."""
    lost_id = int(ctx["lost_report_id"])
    found_id = int(ctx["found_report_id"])

    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    winner = conn.execute(
        """
        SELECT id FROM matches
        WHERE found_report_id = ?
          AND id != ?
          AND status IN ('verified', 'handover_pending', 'returned')
        """,
        (found_id, match_id),
    ).fetchone()
    if winner is not None:
        transition_match(conn, match_id, "on_hold")
        insert_notification(
            conn,
            lost_id,
            ctx["lost_reporter_name"],
            match_id,
            "match_on_hold",
            f"Match #{match_id} was placed on hold because another claimant already verified this item.",
        )
        conn.commit()
        raise HTTPException(
            status_code=409,
            detail="Another claimant has already verified this found item.",
        )

    pin = f"{secrets.randbelow(1_000_000):06d}"
    update_match_attempts(conn, match_id, new_attempts)
    transition_match(conn, match_id, "verified")
    transition_report(conn, lost_id, "verified")
    transition_report(conn, found_id, "verified")
    set_handover_pin_hash(conn, match_id, hash_token(pin))

    competing = conn.execute(
        """
        SELECT m.id, m.lost_report_id, l.reporter_name AS lost_name
        FROM matches m
        JOIN reports l ON l.id = m.lost_report_id
        WHERE m.found_report_id = ?
          AND m.id != ?
          AND m.status IN ('suggested', 'verification_pending')
        """,
        (found_id, match_id),
    ).fetchall()
    for comp in competing:
        transition_match(conn, int(comp["id"]), "on_hold")
        insert_notification(
            conn,
            int(comp["lost_report_id"]),
            comp["lost_name"],
            int(comp["id"]),
            "match_on_hold",
            f"Match #{comp['id']} was placed on hold because another claimant verified the found item.",
        )

    record_event(conn, lost_id, "verification_passed", f"Ownership verified for match #{match_id}.")
    record_event(
        conn,
        lost_id,
        "handover_code_issued",
        f"6-digit handover PIN issued for match #{match_id}.",
    )
    record_event(
        conn,
        found_id,
        "handover_code_issued",
        f"Owner verified for match #{match_id}; awaiting handover PIN confirmation.",
    )
    notify_both_parties(
        conn=conn,
        lost_report_id=lost_id,
        found_report_id=found_id,
        lost_reporter_name=ctx["lost_reporter_name"],
        found_reporter_name=ctx["found_reporter_name"],
        match_id=match_id,
        event_type="verification_passed",
        lost_message=(
            f"Ownership verified for match #{match_id}! Share your 6-digit handover PIN with the finder at meetup."
        ),
        found_message=(
            f"Owner '{claimant_label}' passed ownership verification for match #{match_id}."
        ),
    )
    return VerificationResultResponse(
        passed=True,
        attempts_remaining=attempts_remaining,
        locked=False,
        handover_pin=pin,
    )


def _handle_verification_fail(
    conn: sqlite3.Connection,
    match_id: int,
    ctx: sqlite3.Row,
    new_attempts: int,
    attempts_remaining: int,
    locked: bool,
    claimant_label: str,
) -> VerificationResultResponse:
    """Record failed verification attempt, lock if exhausted, and notify both parties."""
    lost_id = int(ctx["lost_report_id"])
    found_id = int(ctx["found_report_id"])

    update_match_attempts(conn, match_id, new_attempts)
    transition_match(conn, match_id, "locked" if locked else "verification_pending")

    event_type = "verification_locked" if locked else "verification_failed"
    record_event(
        conn,
        lost_id,
        event_type,
        f"Verification failed for match #{match_id} ({attempts_remaining} attempt(s) remaining).",
    )
    suffix = (
        f" Match is now locked after {new_attempts} failed attempts."
        if locked
        else f" {attempts_remaining} attempt(s) remaining."
    )
    notify_both_parties(
        conn=conn,
        lost_report_id=lost_id,
        found_report_id=found_id,
        lost_reporter_name=ctx["lost_reporter_name"],
        found_reporter_name=ctx["found_reporter_name"],
        match_id=match_id,
        event_type=event_type,
        lost_message=f"Verification failed for match #{match_id}.{suffix}",
        found_message=(
            f"A verification attempt by '{claimant_label}' failed for match #{match_id}.{suffix}"
        ),
    )
    return VerificationResultResponse(
        passed=False,
        attempts_remaining=attempts_remaining,
        locked=locked,
    )


def submit_verification_answers(
    conn: sqlite3.Connection,
    match_id: int,
    report_token: str,
    req: VerificationSubmitRequest,
    gemini: GeminiClient,
    settings: Settings,
) -> VerificationResultResponse:
    """Grade claimant answers atomically (lost-report owner only, fail-closed on AI outage)."""
    ctx = get_match_context(conn, match_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Match not found.")

    _assert_token_allowed(report_token, ctx["lost_token_hash"], int(ctx["lost_is_sample"]))

    status = ctx["match_status"]
    attempts_used = int(ctx["attempts_used"])
    if status == "locked" or attempts_used >= settings.max_verification_attempts:
        raise HTTPException(
            status_code=403,
            detail="Verification is locked after reaching the maximum number of attempts.",
        )
    if status in ("verified", "handover_pending", "returned", "on_hold", "rejected"):
        raise HTTPException(
            status_code=409,
            detail=f"Verification is no longer open (current status: {status}).",
        )

    questions = _ensure_questions_exist(conn, match_id, ctx, gemini)
    if len(req.answers) != len(questions):
        raise HTTPException(
            status_code=422,
            detail=f"Expected {len(questions)} answer(s) for this verification challenge.",
        )

    found_item = _found_item_dict(ctx)
    try:
        grade = gemini.grade_answers(questions, req.answers, found_item)
    except VerificationUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="Verification service unavailable; please try again later.",
        ) from exc

    if len(grade.question_correct) != len(questions):
        raise HTTPException(
            status_code=503,
            detail="Verification service unavailable; please try again later.",
        )

    primary_idx = next(
        (i for i, q in enumerate(questions) if q.targets_private_detail), 0
    )
    primary_ok = grade.question_correct[primary_idx]
    correct_count = sum(1 for ok in grade.question_correct if ok)
    share_ok = round(correct_count / len(questions), 1) >= settings.verification_pass_threshold
    passed = primary_ok and share_ok

    new_attempts = attempts_used + 1
    attempts_remaining = max(0, settings.max_verification_attempts - new_attempts)
    locked = (not passed) and (new_attempts >= settings.max_verification_attempts)
    claimant_label = req.claimant_name or ctx["lost_reporter_name"]

    if passed:
        return _handle_verification_pass(
            conn, match_id, ctx, new_attempts, attempts_remaining, claimant_label
        )
    return _handle_verification_fail(
        conn, match_id, ctx, new_attempts, attempts_remaining, locked, claimant_label
    )


def confirm_handover_pin(
    conn: sqlite3.Connection,
    match_id: int,
    report_token: str,
    pin: str,
) -> RecoveryResponse:
    """Confirm 6-digit handover PIN (finder only) and mark match + reports returned."""
    ctx = get_match_context(conn, match_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Match not found.")

    _assert_token_allowed(report_token, ctx["found_token_hash"], int(ctx["found_is_sample"]))

    status = ctx["match_status"]
    if status == "returned":
        raise HTTPException(
            status_code=409,
            detail="This match has already been returned.",
        )
    if status not in ("verified", "handover_pending") or not ctx["handover_pin_hash"]:
        raise HTTPException(
            status_code=403,
            detail="Ownership must be verified before confirming handover.",
        )

    attempts = int(ctx["handover_attempts"])
    if bool(ctx["handover_locked"]) or attempts >= MAX_HANDOVER_PIN_ATTEMPTS:
        raise HTTPException(
            status_code=403,
            detail="Handover is locked after 5 failed PIN attempts.",
        )

    if not hmac.compare_digest(hash_token(pin), ctx["handover_pin_hash"]):
        new_attempts = attempts + 1
        locked = new_attempts >= MAX_HANDOVER_PIN_ATTEMPTS
        update_handover_attempt(conn, match_id, new_attempts, locked)
        conn.commit()
        if locked:
            raise HTTPException(
                status_code=403,
                detail="Handover is locked after 5 failed PIN attempts.",
            )
        raise HTTPException(
            status_code=400,
            detail=f"Invalid handover PIN. {MAX_HANDOVER_PIN_ATTEMPTS - new_attempts} attempt(s) remaining.",
        )

    transition_match(conn, match_id, "returned")
    transition_report(conn, int(ctx["lost_report_id"]), "returned")
    transition_report(conn, int(ctx["found_report_id"]), "returned")

    record_event(
        conn,
        int(ctx["lost_report_id"]),
        "recovered",
        f"Item returned via handover PIN for match #{match_id}.",
    )
    record_event(
        conn,
        int(ctx["found_report_id"]),
        "recovered",
        f"Handover PIN confirmed; match #{match_id} marked returned.",
    )
    notify_both_parties(
        conn=conn,
        lost_report_id=int(ctx["lost_report_id"]),
        found_report_id=int(ctx["found_report_id"]),
        lost_reporter_name=ctx["lost_reporter_name"],
        found_reporter_name=ctx["found_reporter_name"],
        match_id=match_id,
        event_type="recovered",
        lost_message=f"Match #{match_id} marked as returned!",
        found_message=f"Match #{match_id} marked as returned!",
    )

    handover_instructions = (
        f"Handover confirmed near {ctx['found_location']}. Both reports are now marked returned."
    )
    return RecoveryResponse(
        match_id=match_id,
        status="returned",
        handover_instructions=handover_instructions,
        finder_name=ctx["found_reporter_name"],
        finder_contact=ctx["found_reporter_contact"],
        owner_name=ctx["lost_reporter_name"],
        owner_contact=ctx["lost_reporter_contact"],
    )
