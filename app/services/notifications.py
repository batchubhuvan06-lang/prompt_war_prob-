"""In-app notification helper for Lost & Found workflow events."""

import sqlite3
from app.db import insert_notification


def notify_both_parties(
    conn: sqlite3.Connection,
    lost_report_id: int,
    found_report_id: int,
    lost_reporter_name: str,
    found_reporter_name: str,
    match_id: int,
    event_type: str,
    lost_message: str,
    found_message: str,
) -> None:
    """Create in-app notifications scoped to both the lost and found reports."""
    insert_notification(
        conn, lost_report_id, lost_reporter_name, match_id, event_type, lost_message
    )
    insert_notification(
        conn, found_report_id, found_reporter_name, match_id, event_type, found_message
    )
