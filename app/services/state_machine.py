"""Central status state machine with explicit allowed-transitions tables."""

import sqlite3
from fastapi import HTTPException

from app.models import MatchStatus, ReportStatus

ALLOWED_REPORT_TRANSITIONS: dict[ReportStatus, set[ReportStatus]] = {
    "open": {"potential_match", "verification_pending", "closed"},
    "potential_match": {"verification_pending", "verified", "open", "closed"},
    "verification_pending": {"verified", "potential_match", "open", "closed"},
    "verified": {"handover_pending", "returned", "closed"},
    "handover_pending": {"returned", "closed"},
    "returned": set(),
    "closed": set(),
}

ALLOWED_MATCH_TRANSITIONS: dict[MatchStatus, set[MatchStatus]] = {
    "suggested": {
        "verification_pending",
        "verified",
        "locked",
        "rejected",
        "on_hold",
    },
    "verification_pending": {"verified", "locked", "rejected", "on_hold"},
    "verified": {"handover_pending", "returned", "on_hold"},
    "handover_pending": {"returned", "locked"},
    "on_hold": {"suggested", "rejected"},
    "locked": {"rejected"},
    "returned": set(),
    "rejected": set(),
}


def transition_report(
    conn: sqlite3.Connection, report_id: int, new_status: ReportStatus
) -> ReportStatus:
    """Validate and apply a report status transition; raise 409 if invalid."""
    row = conn.execute(
        "SELECT status FROM reports WHERE id = ?", (report_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Report not found.")
    current: ReportStatus = row["status"]
    if current == new_status:
        return current
    if new_status not in ALLOWED_REPORT_TRANSITIONS.get(current, set()):
        raise HTTPException(
            status_code=409,
            detail=f"Invalid report status transition: {current} -> {new_status}.",
        )
    conn.execute(
        "UPDATE reports SET status = ? WHERE id = ?", (new_status, report_id)
    )
    return new_status


def transition_match(
    conn: sqlite3.Connection, match_id: int, new_status: MatchStatus
) -> MatchStatus:
    """Validate and apply a match status transition; raise 409 if invalid."""
    row = conn.execute(
        "SELECT status FROM matches WHERE id = ?", (match_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Match not found.")
    current: MatchStatus = row["status"]
    if current == new_status:
        return current
    if new_status not in ALLOWED_MATCH_TRANSITIONS.get(current, set()):
        raise HTTPException(
            status_code=409,
            detail=f"Invalid match status transition: {current} -> {new_status}.",
        )
    conn.execute(
        "UPDATE matches SET status = ? WHERE id = ?", (new_status, match_id)
    )
    return new_status
