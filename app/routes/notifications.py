"""Routes for listing and acknowledging token-scoped in-app notifications."""

from typing import Annotated
from fastapi import APIRouter, Header, HTTPException, Request

from app.config import Settings
from app.db import (
    get_conn,
    get_report_by_token,
    list_notifications_for_report,
    mark_notification_read_for_report,
)
from app.models import NotificationPublic

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationPublic])
def get_notifications(
    request: Request,
    x_report_token: Annotated[str | None, Header(alias="X-Report-Token")] = None,
) -> list[NotificationPublic]:
    """List in-app notifications for the report authenticated by X-Report-Token."""
    if not x_report_token or not x_report_token.strip():
        raise HTTPException(status_code=401, detail="X-Report-Token header is required.")

    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        report = get_report_by_token(conn, x_report_token.strip())
        if report is None:
            raise HTTPException(status_code=401, detail="Invalid report token.")
        return list_notifications_for_report(conn, report_id=int(report["id"]))


@router.post("/{notification_id}/read")
def read_notification(
    request: Request,
    notification_id: int,
    x_report_token: Annotated[str | None, Header(alias="X-Report-Token")] = None,
) -> dict[str, bool]:
    """Mark a notification as read (requires owning report's X-Report-Token)."""
    if not x_report_token or not x_report_token.strip():
        raise HTTPException(status_code=401, detail="X-Report-Token header is required.")

    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        report = get_report_by_token(conn, x_report_token.strip())
        if report is None:
            raise HTTPException(status_code=401, detail="Invalid report token.")
        updated = mark_notification_read_for_report(
            conn, notification_id=notification_id, report_id=int(report["id"])
        )
    if not updated:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"ok": True}
