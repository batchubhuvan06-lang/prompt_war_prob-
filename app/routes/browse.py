"""Routes for categories, privacy-safe public browsing, item detail, and cached stats."""

from threading import Lock
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from app.config import Settings
from app.db import browse_reports, get_browse_detail, get_conn, get_stats
from app.models import (
    CATEGORY_CATALOG,
    BrowseDetailPublic,
    BrowseResponse,
    CategoryInfo,
    ItemCategory,
    ReportKind,
    StatsResponse,
)

router = APIRouter(prefix="/api", tags=["browse"])

_STATS_TTL_SECONDS = 30.0
_stats_cache: dict[str, tuple[float, StatsResponse]] = {}
_stats_lock = Lock()


@router.get("/categories", response_model=list[CategoryInfo])
def list_categories() -> list[CategoryInfo]:
    """Return the supported item categories with emojis and display labels."""
    return [CategoryInfo(**item) for item in CATEGORY_CATALOG]


@router.get("/browse", response_model=BrowseResponse)
def public_browse(
    request: Request,
    kind: Annotated[ReportKind | None, Query()] = "found",
    category: Annotated[ItemCategory | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    city: Annotated[str | None, Query(max_length=100)] = None,
    sort: Annotated[Literal["newest", "oldest"], Query()] = "newest",
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=24)] = 12,
) -> BrowseResponse:
    """Browse active public reports with strict pagination and zero PII/private fields."""
    settings: Settings = request.app.state.settings
    q_clean = q.strip() if q else None
    city_clean = city.strip() if city else None

    with get_conn(settings.db_path) as conn:
        items, total = browse_reports(
            conn,
            kind=kind,
            category=category,
            q=q_clean or None,
            city=city_clean or None,
            sort=sort,
            page=page,
            page_size=page_size,
        )
    return BrowseResponse(items=items, page=page, page_size=page_size, total=total)


@router.get("/browse/{report_id}", response_model=BrowseDetailPublic)
def public_browse_detail(request: Request, report_id: int) -> BrowseDetailPublic:
    """Return privacy-safe public detail view for a single active report."""
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        detail = get_browse_detail(conn, report_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Item not found.")
    return detail


@router.get("/stats", response_model=StatsResponse)
def platform_stats(request: Request) -> StatsResponse:
    """Return aggregate counts of reports, matches, and returned items (30s TTL cache)."""
    settings: Settings = request.app.state.settings
    now = time.monotonic()
    with _stats_lock:
        cached = _stats_cache.get(settings.db_path)
        if cached and (now - cached[0]) < _STATS_TTL_SECONDS:
            return cached[1]

    with get_conn(settings.db_path) as conn:
        stats = get_stats(conn)

    with _stats_lock:
        _stats_cache[settings.db_path] = (now, stats)
    return stats
