"""Two-stage matching agent: deterministic prefilter, component scores, and AI scoring."""

from datetime import datetime, timedelta, timezone
import math
import re
import sqlite3
from typing import Any
from fastapi import HTTPException

from app.config import Settings
from app.db import (
    find_candidate_rows,
    get_cached_match_pairs,
    get_report_row,
    record_event,
    upsert_match,
)
from app.services.gemini import GeminiClient
from app.services.images import make_thumbnail_bytes
from app.services.notifications import notify_both_parties
from app.services.state_machine import transition_report

EARTH_RADIUS_KM = 6371.0
MAX_CANDIDATES_FOR_AI = 5
MAX_IMAGE_COMPARE_CANDIDATES = 3
MAX_TIME_WINDOW_HOURS = 168.0  # 7 days


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle distance in kilometers between two coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_KM * c


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_within_time_window(lost_occurred_at: str, found_occurred_at: str) -> bool:
    """Return True if found_occurred_at is within [lost - 2h, lost + 7 days]."""
    lost_dt = _parse_iso(lost_occurred_at)
    found_dt = _parse_iso(found_occurred_at)
    earliest = lost_dt - timedelta(hours=2)
    latest = lost_dt + timedelta(days=7)
    return earliest <= found_dt <= latest


def compute_location_score(dist_km: float, max_distance_km: float) -> int:
    """Deterministic 0-100 location score from GPS distance (closer = higher)."""
    if max_distance_km <= 0:
        return 100
    ratio = max(0.0, 1.0 - (dist_km / max_distance_km))
    return max(0, min(100, int(round(ratio * 100))))


def compute_text_location_score(
    target: dict[str, Any], cand: dict[str, Any]
) -> int:
    """Case-insensitive place/city token overlap score (lower weight than GPS)."""
    t_text = f"{target.get('place', '')} {target.get('city') or ''}".lower()
    c_text = f"{cand.get('place', '')} {cand.get('city') or ''}".lower()
    t_tokens = set(re.findall(r"[a-z0-9]+", t_text))
    c_tokens = set(re.findall(r"[a-z0-9]+", c_text))
    union = t_tokens | c_tokens
    if not union:
        return 0
    return int(round((len(t_tokens & c_tokens) / len(union)) * 60))


def compute_time_score(ts1: str, ts2: str) -> int:
    """Deterministic 0-100 time proximity score (closer = higher)."""
    diff_hours = abs((_parse_iso(ts2) - _parse_iso(ts1)).total_seconds()) / 3600.0
    ratio = max(0.0, 1.0 - (diff_hours / MAX_TIME_WINDOW_HOURS))
    return max(0, min(100, int(round(ratio * 100))))


def _has_coords(item: dict[str, Any]) -> bool:
    return item.get("lat") is not None and item.get("lng") is not None


def prefilter_candidates(
    target: dict[str, Any],
    candidates: list[dict[str, Any]],
    max_distance_km: float = 5.0,
    already_matched_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Step A (no AI): filter by category, time window, and GPS/place; return top 5."""
    excluded = already_matched_ids or set()
    target_kind = target["kind"]
    scored: list[tuple[float, dict[str, Any]]] = []

    for cand in candidates:
        cand_id = int(cand["id"])
        if cand_id in excluded or cand_id == int(target["id"]):
            continue
        if cand["kind"] == target_kind:
            continue
        if cand["category"] != target["category"]:
            continue

        lost_ts = (
            target["occurred_at"] if target_kind == "lost" else cand["occurred_at"]
        )
        found_ts = (
            cand["occurred_at"] if target_kind == "lost" else target["occurred_at"]
        )
        if not is_within_time_window(lost_ts, found_ts):
            continue

        if _has_coords(target) and _has_coords(cand):
            dist = haversine_km(
                float(target["lat"]),
                float(target["lng"]),
                float(cand["lat"]),
                float(cand["lng"]),
            )
            if dist <= max_distance_km:
                scored.append((dist, cand))
        else:
            t_city = (target.get("city") or "").strip().lower()
            c_city = (cand.get("city") or "").strip().lower()
            if t_city and c_city and t_city != c_city:
                continue
            loc_sim = compute_text_location_score(target, cand)
            scored.append((100.0 - loc_sim, cand))

    scored.sort(key=lambda item: item[0])
    return [item[1] for item in scored[:MAX_CANDIDATES_FOR_AI]]


def validate_suggested_report(
    conn: sqlite3.Connection, target_kind: str, suggested_report_id: int
) -> dict[str, Any]:
    """Validate an explicit browse-claim target report."""
    row = get_report_row(conn, suggested_report_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Suggested report not found.")
    if row["kind"] == target_kind:
        raise HTTPException(
            status_code=400,
            detail="Suggested report must be of the opposite kind (lost vs found).",
        )
    if row["status"] in ("returned", "closed"):
        raise HTTPException(
            status_code=409,
            detail="Suggested report is already returned or closed.",
        )
    return dict(row)


def run_matching_for_report(
    conn: sqlite3.Connection,
    report_id: int,
    gemini: GeminiClient,
    settings: Settings,
    suggested_report_id: int | None = None,
) -> int:
    """Run Step A prefilter and Step B component + AI scoring for a report."""
    target_row = get_report_row(conn, report_id)
    if target_row is None or target_row["status"] in ("returned", "closed"):
        return 0

    target = dict(target_row)
    opposite_kind = "found" if target["kind"] == "lost" else "lost"
    candidate_rows = find_candidate_rows(conn, opposite_kind, target["category"])
    already_matched = get_cached_match_pairs(conn, report_id, target["kind"])

    top_candidates = prefilter_candidates(
        target=target,
        candidates=[dict(r) for r in candidate_rows],
        max_distance_km=settings.match_distance_km,
        already_matched_ids=already_matched,
    )

    browse_ids: set[int] = set()
    if suggested_report_id is not None:
        suggested = validate_suggested_report(conn, target["kind"], suggested_report_id)
        browse_ids.add(int(suggested["id"]))
        if all(int(c["id"]) != int(suggested["id"]) for c in top_candidates):
            top_candidates.insert(0, suggested)

    record_event(
        conn,
        report_id,
        "candidates_found",
        f"Found {len(top_candidates)} candidate(s) for scoring.",
    )
    if not top_candidates:
        return 0

    cand_by_id = {int(c["id"]): c for c in top_candidates}
    if hasattr(gemini, "score_candidates_with_method"):
        ai_scores, method = gemini.score_candidates_with_method(target, top_candidates)
    else:
        ai_scores = gemini.score_candidates(target, top_candidates)
        method = "ai"

    image_scores: dict[int, int] = {}
    target_thumb = make_thumbnail_bytes(settings.upload_dir, target.get("image_filename"))
    if target_thumb is not None:
        cand_thumbs: list[tuple[int, bytes, str]] = []
        for cand in top_candidates[:MAX_IMAGE_COMPARE_CANDIDATES]:
            c_thumb = make_thumbnail_bytes(
                settings.upload_dir, cand.get("image_filename")
            )
            if c_thumb is not None:
                cand_thumbs.append((int(cand["id"]), c_thumb[0], c_thumb[1]))
        if cand_thumbs:
            for img_res in gemini.compare_images(target_thumb, cand_thumbs):
                image_scores[img_res.candidate_id] = img_res.image_score

    new_matches = 0
    for item in ai_scores:
        if item.candidate_id not in cand_by_id:
            continue

        cand = cand_by_id[item.candidate_id]
        has_gps = _has_coords(target) and _has_coords(cand)
        if has_gps:
            dist_km = haversine_km(
                float(target["lat"]),
                float(target["lng"]),
                float(cand["lat"]),
                float(cand["lng"]),
            )
            loc_score = compute_location_score(dist_km, settings.match_distance_km)
        else:
            loc_score = compute_text_location_score(target, cand)

        time_score = compute_time_score(target["occurred_at"], cand["occurred_at"])
        text_score = item.score
        img_score = image_scores.get(item.candidate_id)

        loc_weight = 0.15 if has_gps else 0.08
        time_weight = 0.10 if has_gps else 0.07
        if img_score is not None:
            text_weight = round(1.0 - 0.25 - loc_weight - time_weight, 2)
            final_score = int(
                round(
                    text_weight * text_score
                    + 0.25 * img_score
                    + loc_weight * loc_score
                    + time_weight * time_score
                )
            )
        else:
            text_weight = round(1.0 - loc_weight - time_weight, 2)
            final_score = int(
                round(
                    text_weight * text_score
                    + loc_weight * loc_score
                    + time_weight * time_score
                )
            )

        if item.colour_only or item.category_only:
            final_score = min(50, final_score)

        final_score = max(0, min(100, final_score))
        is_browse = item.candidate_id in browse_ids

        if not is_browse and final_score < settings.match_score_threshold:
            continue

        if target["kind"] == "lost":
            lost_row, found_row = target, cand
        else:
            lost_row, found_row = cand, target

        match_id, is_new = upsert_match(
            conn=conn,
            lost_report_id=int(lost_row["id"]),
            found_report_id=int(found_row["id"]),
            score=final_score,
            text_score=text_score,
            image_score=img_score,
            time_score=time_score,
            location_score=loc_score,
            reasons=item.reasons,
            method=method,
            source="browse" if is_browse else "auto",
        )
        if is_new:
            new_matches += 1
            if lost_row["status"] == "open":
                transition_report(conn, int(lost_row["id"]), "potential_match")
            if found_row["status"] == "open":
                transition_report(conn, int(found_row["id"]), "potential_match")

            record_event(
                conn,
                int(lost_row["id"]),
                "match_scored",
                f"Match #{match_id} scored {final_score}% ({method}).",
            )
            record_event(
                conn,
                int(found_row["id"]),
                "match_scored",
                f"Match #{match_id} scored {final_score}% ({method}).",
            )
            notify_both_parties(
                conn=conn,
                lost_report_id=int(lost_row["id"]),
                found_report_id=int(found_row["id"]),
                lost_reporter_name=lost_row["reporter_name"],
                found_reporter_name=found_row["reporter_name"],
                match_id=match_id,
                event_type="new_match",
                lost_message=(
                    f"Potential match #{match_id} ({final_score}%) found for your lost "
                    f"item '{lost_row['short_summary']}' near {found_row['location_label']}."
                ),
                found_message=(
                    f"Potential match #{match_id} ({final_score}%) for the item you found "
                    f"'{found_row['short_summary']}'."
                ),
            )
            record_event(
                conn,
                int(lost_row["id"]),
                "notified",
                f"Notified owner about match #{match_id}.",
            )
            record_event(
                conn,
                int(found_row["id"]),
                "notified",
                f"Notified finder about match #{match_id}.",
            )
    return new_matches
