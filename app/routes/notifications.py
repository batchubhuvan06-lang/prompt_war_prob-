"""Routes for listing and acknowledging token-scoped in-app notifications."""

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import Settings
from app.db import (
    get_conn,
    get_report_by_token,
    list_notifications_for_report,
    mark_notification_read_for_report,
)
from app.models import NotificationPublic
from app.routes.deps import require_report_token

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _get_authenticated_report_id(conn: sqlite3.Connection, token: str) -> int:
    """Resolve a report token to its report ID or raise 401."""
    report = get_report_by_token(conn, token)
    if report is None:
        raise HTTPException(status_code=401, detail="Invalid report token.")
    return int(report["id"])


@router.get("", response_model=list[NotificationPublic])
def get_notifications(
    request: Request,
    report_token: str = Depends(require_report_token),
) -> list[NotificationPublic]:
    """List in-app notifications for the report authenticated by X-Report-Token."""
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        report_id = _get_authenticated_report_id(conn, report_token)
        return list_notifications_for_report(conn, report_id=report_id)


@router.post("/{notification_id}/read")
def read_notification(
    request: Request,
    notification_id: int,
    report_token: str = Depends(require_report_token),
) -> dict[str, bool]:
    """Mark a notification as read (requires owning report's X-Report-Token)."""
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        report_id = _get_authenticated_report_id(conn, report_token)
        updated = mark_notification_read_for_report(
            conn, notification_id=notification_id, report_id=report_id
        )
    if not updated:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"ok": True}
