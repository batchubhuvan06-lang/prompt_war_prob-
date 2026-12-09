"""Routes for creating and listing lost/found item reports and timelines."""

import hmac
from pathlib import Path
import re
import secrets
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.config import Settings
from app.db import (
    find_recent_duplicate,
    get_conn,
    get_report_row,
    hash_token,
    insert_report,
    list_events_for_report,
    list_reports,
    record_event,
)
from app.models import (
    ItemCategory,
    ReportCreate,
    ReportCreateResponse,
    ReportKind,
    ReportPublic,
    ReportStatus,
    TimelineEventPublic,
)
from app.routes.deps import require_report_token
from app.services.images import process_and_save_image
from app.services.matching import run_matching_for_report, validate_suggested_report
from app.services.rate_limit import rate_limit_dependency

router = APIRouter(prefix="/api/reports", tags=["reports"])

_SAFE_IMAGE_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")


@router.post(
    "",
    response_model=ReportCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("reports_write"))],
)
async def create_report(
    request: Request,
    kind: Annotated[str, Form()],
    category: Annotated[str, Form()],
    reporter_name: Annotated[str, Form()],
    reporter_contact: Annotated[str, Form()],
    description: Annotated[str, Form()],
    occurred_at: Annotated[str, Form()],
    place: Annotated[str | None, Form()] = None,
    location_label: Annotated[str | None, Form()] = None,
    city: Annotated[str | None, Form()] = None,
    lat: Annotated[float | None, Form()] = None,
    lng: Annotated[float | None, Form()] = None,
    private_detail: Annotated[str | None, Form()] = None,
    suggested_report_id: Annotated[int | None, Form()] = None,
    image: UploadFile | None = File(default=None),
) -> ReportCreateResponse:
    """Intake agent endpoint: validate input, check duplicates, extract attributes, and match."""
    resolved_place = (place or location_label or "").strip()
    try:
        payload = ReportCreate.model_validate(
            {
                "kind": kind,
                "category": category,
                "reporter_name": reporter_name,
                "reporter_contact": reporter_contact,
                "description": description,
                "place": resolved_place,
                "city": city,
                "lat": lat,
                "lng": lng,
                "occurred_at": occurred_at,
                "private_detail": private_detail,
                "suggested_report_id": suggested_report_id,
            }
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    settings: Settings = request.app.state.settings
    gemini = request.app.state.gemini

    with get_conn(settings.db_path) as conn:
        dup_id = find_recent_duplicate(
            conn,
            reporter_contact=payload.reporter_contact,
            category=payload.category,
            description=payload.description,
        )
        if dup_id is not None:
            raise HTTPException(
                status_code=409,
                detail=f"A similar report was already submitted within 24 hours (existing report #{dup_id}).",
            )
        if payload.suggested_report_id is not None:
            validate_suggested_report(conn, payload.kind, payload.suggested_report_id)

    image_bytes: bytes | None = None
    image_mime: str | None = None
    image_filename: str | None = None
    if image is not None and image.filename:
        image_bytes, image_mime, image_filename = await process_and_save_image(
            image, settings.upload_dir
        )

    attrs = gemini.extract_attributes(
        description=payload.description,
        location_label=payload.place,
        image_bytes=image_bytes,
        image_mime=image_mime,
    )

    raw_token = secrets.token_urlsafe(32)
    token_digest = hash_token(raw_token)

    with get_conn(settings.db_path) as conn:
        report = insert_report(conn, payload, attrs, image_filename, token_digest)
        record_event(
            conn,
            report.id,
            "reported",
            f"Created {payload.kind} report in category '{payload.category}'.",
        )
        record_event(
            conn,
            report.id,
            "ai_extracted",
            f"Extracted attributes (color={attrs.color}, brand={attrs.brand}).",
        )
        matches_found = run_matching_for_report(
            conn,
            report.id,
            gemini,
            settings,
            suggested_report_id=payload.suggested_report_id,
        )

    return ReportCreateResponse(
        report=report, report_token=raw_token, matches_found=matches_found
    )


@router.get("/{report_id}/timeline", response_model=list[TimelineEventPublic])
def get_report_timeline(
    request: Request,
    report_id: int,
    token: str = Depends(require_report_token),
) -> list[TimelineEventPublic]:
    """Return the agent workflow timeline for a report (requires owning X-Report-Token)."""
    settings: Settings = request.app.state.settings
    provided_hash = hash_token(token)
    with get_conn(settings.db_path) as conn:
        row = get_report_row(conn, report_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Report not found.")
        if token.startswith("demo-") and not row["is_sample"]:
            raise HTTPException(
                status_code=403,
                detail="Demo sample tokens may only be used on sample reports.",
            )
        if not hmac.compare_digest(provided_hash, row["token_hash"]):
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to view this report's timeline.",
            )
        return list_events_for_report(conn, report_id)


@router.get("", response_model=list[ReportPublic])
def get_reports(
    request: Request,
    kind: ReportKind | None = None,
    category: ItemCategory | None = None,
    status_filter: ReportStatus | None = None,
) -> list[ReportPublic]:
    """List public lost and found reports (never includes private_detail or token_hash)."""
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        return list_reports(
            conn, kind=kind, category=category, status=status_filter
        )


@router.get("/images/{filename}")
def get_report_image(request: Request, filename: str) -> FileResponse:
    """Serve a sanitized uploaded image safely."""
    if not _SAFE_IMAGE_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid image filename.")
    settings: Settings = request.app.state.settings
    upload_root = Path(settings.upload_dir).resolve()
    file_path = (upload_root / filename).resolve()
    if not file_path.is_relative_to(upload_root) or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found.")
    return FileResponse(file_path)
