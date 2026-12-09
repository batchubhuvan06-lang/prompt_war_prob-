"""Central status state machine with explicit allowed-transitions tables."""

import sqlite3
from typing import TypeVar

from fastapi import HTTPException

from app.models import MatchStatus, ReportStatus

_StatusT = TypeVar("_StatusT", ReportStatus, MatchStatus)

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


def _transition_status(
    conn: sqlite3.Connection,
    table: str,
    entity_label: str,
    entity_id: int,
    new_status: _StatusT,
    allowed_map: dict[_StatusT, set[_StatusT]],
) -> _StatusT:
    row = conn.execute(
        f"SELECT status FROM {table} WHERE id = ?", (entity_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"{entity_label} not found.")
    current: _StatusT = row["status"]
    if current == new_status:
        return current
    if new_status not in allowed_map.get(current, set()):
        raise HTTPException(
            status_code=409,
            detail=f"Invalid {entity_label.lower()} status transition: {current} -> {new_status}.",
        )
    conn.execute(
        f"UPDATE {table} SET status = ? WHERE id = ?", (new_status, entity_id)
    )
    return new_status


def transition_report(
    conn: sqlite3.Connection, report_id: int, new_status: ReportStatus
) -> ReportStatus:
    """Validate and apply a report status transition; raise 409 if invalid."""
    return _transition_status(
        conn, "reports", "Report", report_id, new_status, ALLOWED_REPORT_TRANSITIONS
    )


def transition_match(
    conn: sqlite3.Connection, match_id: int, new_status: MatchStatus
) -> MatchStatus:
    """Validate and apply a match status transition; raise 409 if invalid."""
    return _transition_status(
        conn, "matches", "Match", match_id, new_status, ALLOWED_MATCH_TRANSITIONS
    )
