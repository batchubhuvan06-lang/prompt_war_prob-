"""SQLite schema, connection management, and parameterized queries."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Iterator

from app.models import (
    BrowseDetailPublic,
    BrowseItemPublic,
    ExtractedAttributes,
    MatchPublic,
    MatchStatus,
    NotificationPublic,
    ReportCreate,
    ReportPublic,
    StatsResponse,
    TimelineEventPublic,
    VerificationQuestionItem,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('lost', 'found')),
    reporter_name TEXT NOT NULL,
    reporter_contact TEXT NOT NULL,
    description TEXT NOT NULL,
    place TEXT NOT NULL,
    city TEXT,
    location_label TEXT NOT NULL,
    lat REAL,
    lng REAL,
    occurred_at TEXT NOT NULL,
    private_detail TEXT,
    token_hash TEXT NOT NULL,
    category TEXT NOT NULL,
    color TEXT NOT NULL,
    brand TEXT NOT NULL,
    distinguishing_marks TEXT NOT NULL,
    short_summary TEXT NOT NULL,
    image_filename TEXT,
    is_sample INTEGER NOT NULL DEFAULT 0,
    sample_key TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'open' CHECK (
        status IN (
            'open', 'potential_match', 'verification_pending',
            'verified', 'handover_pending', 'returned', 'closed'
        )
    ),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_kind_cat_time
    ON reports (kind, category, occurred_at);

CREATE INDEX IF NOT EXISTS idx_reports_status
    ON reports (status);

CREATE INDEX IF NOT EXISTS idx_reports_token_hash
    ON reports (token_hash);

CREATE INDEX IF NOT EXISTS idx_reports_city
    ON reports (city);

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lost_report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    found_report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    score INTEGER NOT NULL,
    text_score INTEGER NOT NULL DEFAULT 0,
    image_score INTEGER,
    time_score INTEGER NOT NULL DEFAULT 0,
    location_score INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL,
    reasons_json TEXT NOT NULL DEFAULT '[]',
    method TEXT NOT NULL DEFAULT 'ai' CHECK (method IN ('ai', 'fallback')),
    source TEXT NOT NULL DEFAULT 'auto' CHECK (source IN ('auto', 'browse')),
    status TEXT NOT NULL DEFAULT 'suggested' CHECK (
        status IN (
            'suggested', 'verification_pending', 'verified', 'locked',
            'handover_pending', 'returned', 'rejected', 'on_hold'
        )
    ),
    attempts_used INTEGER NOT NULL DEFAULT 0,
    handover_pin_hash TEXT,
    handover_attempts INTEGER NOT NULL DEFAULT 0,
    handover_locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (lost_report_id, found_report_id)
);

CREATE INDEX IF NOT EXISTS idx_matches_status
    ON matches (status);

CREATE INDEX IF NOT EXISTS idx_matches_found_id
    ON matches (found_report_id);

CREATE TABLE IF NOT EXISTS verification_challenges (
    match_id INTEGER PRIMARY KEY REFERENCES matches(id) ON DELETE CASCADE,
    questions_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    recipient_name TEXT NOT NULL,
    match_id INTEGER REFERENCES matches(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notifications_report_id
    ON notifications (report_id, id DESC);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    step TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_report_id
    ON events (report_id, id ASC);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    """Compute SHA-256 hex digest of a report secret token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_SAFE_SEED_SVG_RE = re.compile(r"^[a-z0-9_]+\.svg$")


def _resolve_image_url(image_filename: str | None, category: str) -> str | None:
    if not image_filename:
        return None
    if category == "documents_ids":
        return None
    if image_filename.startswith("seed:"):
        svg_name = image_filename.split(":", 1)[1]
        if not _SAFE_SEED_SVG_RE.match(svg_name):
            return None
        return f"/static/seed/{svg_name}"
    return f"/api/reports/images/{image_filename}"


def _public_summary(row: sqlite3.Row) -> str:
    if row["category"] == "documents_ids":
        place_str = row["city"] or row["place"] or "your area"
        return f"An ID card or document was {row['kind']} in {place_str}"
    return row["short_summary"]


def init_db(db_path: str) -> None:
    """Initialize SQLite schema and indexes."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def get_conn(db_path: str) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row_factory and foreign keys enabled."""
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_report_public(row: sqlite3.Row) -> ReportPublic:
    return ReportPublic(
        id=row["id"],
        kind=row["kind"],
        reporter_name=row["reporter_name"],
        description=row["description"],
        place=row["place"],
        location_label=row["location_label"],
        city=row["city"],
        lat=row["lat"],
        lng=row["lng"],
        occurred_at=row["occurred_at"],
        category=row["category"],
        color=row["color"],
        brand=row["brand"],
        distinguishing_marks=row["distinguishing_marks"],
        short_summary=_public_summary(row),
        image_url=_resolve_image_url(row["image_filename"], row["category"]),
        is_sample=bool(row["is_sample"]),
        status=row["status"],
        created_at=row["created_at"],
    )


def insert_report(
    conn: sqlite3.Connection,
    payload: ReportCreate,
    attrs: ExtractedAttributes,
    image_filename: str | None,
    token_hash: str,
    is_sample: bool = False,
    sample_key: str | None = None,
) -> ReportPublic:
    """Insert a new lost/found report and return its public representation."""
    private_detail = payload.private_detail if payload.kind == "found" else None
    created_at = utc_now_iso()
    location_label = (
        f"{payload.place}, {payload.city}" if payload.city else payload.place
    )
    cursor = conn.execute(
        """
        INSERT INTO reports (
            kind, reporter_name, reporter_contact, description, place, city,
            location_label, lat, lng, occurred_at, private_detail, token_hash,
            category, color, brand, distinguishing_marks, short_summary,
            image_filename, is_sample, sample_key, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
        """,
        (
            payload.kind,
            payload.reporter_name,
            payload.reporter_contact,
            payload.description,
            payload.place,
            payload.city,
            location_label,
            payload.lat,
            payload.lng,
            payload.occurred_at.isoformat(),
            private_detail,
            token_hash,
            payload.category,
            attrs.color,
            attrs.brand,
            attrs.distinguishing_marks,
            attrs.short_summary,
            image_filename,
            1 if is_sample else 0,
            sample_key,
            created_at,
        ),
    )
    report_id = cursor.lastrowid
    row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if row is None:
        raise RuntimeError("Failed to fetch newly inserted report.")
    return _row_to_report_public(row)


def find_recent_duplicate(
    conn: sqlite3.Connection,
    reporter_contact: str,
    category: str,
    description: str,
    hours: int = 24,
) -> int | None:
    """Return existing report ID if same contact + category + similar description within 24h."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = conn.execute(
        """
        SELECT id, description FROM reports
        WHERE LOWER(reporter_contact) = LOWER(?)
          AND category = ?
          AND created_at >= ?
          AND status NOT IN ('closed')
        ORDER BY id DESC LIMIT 10
        """,
        (reporter_contact.strip(), category, cutoff),
    ).fetchall()
    desc_norm = description.strip().lower()
    for r in rows:
        ratio = SequenceMatcher(None, desc_norm, r["description"].strip().lower()).ratio()
        if ratio >= 0.8:
            return int(r["id"])
    return None


def close_expired_reports(conn: sqlite3.Connection, expiry_days: int = 60) -> int:
    """Mark non-returned reports older than expiry_days as closed."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=expiry_days)).isoformat()
    cursor = conn.execute(
        """
        UPDATE reports
        SET status = 'closed'
        WHERE occurred_at < ?
          AND status NOT IN ('returned', 'closed')
        """,
        (cutoff,),
    )
    return cursor.rowcount


def get_report_by_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """Look up a report row by its raw secret token."""
    digest = hash_token(token)
    return conn.execute(
        "SELECT * FROM reports WHERE token_hash = ?", (digest,)
    ).fetchone()


def list_reports(
    conn: sqlite3.Connection,
    kind: str | None = None,
    category: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[ReportPublic]:
    """List reports with optional filters."""
    clauses: list[str] = []
    params: list[object] = []
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    rows = conn.execute(
        f"SELECT * FROM reports {where_sql} ORDER BY id DESC LIMIT ?",
        tuple(params),
    ).fetchall()
    return [_row_to_report_public(r) for r in rows]


def get_report_row(conn: sqlite3.Connection, report_id: int) -> sqlite3.Row | None:
    """Fetch raw report row (internal use only; contains private_detail)."""
    return conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()


def find_candidate_rows(
    conn: sqlite3.Connection,
    opposite_kind: str,
    category: str,
) -> list[sqlite3.Row]:
    """Fetch active candidate reports of opposite kind and same category."""
    return conn.execute(
        """
        SELECT * FROM reports
        WHERE kind = ? AND category = ?
          AND status IN ('open', 'potential_match', 'verification_pending')
        ORDER BY occurred_at DESC
        LIMIT 100
        """,
        (opposite_kind, category),
    ).fetchall()


def upsert_match(
    conn: sqlite3.Connection,
    lost_report_id: int,
    found_report_id: int,
    score: int,
    text_score: int,
    image_score: int | None,
    time_score: int,
    location_score: int,
    reasons: list[str],
    method: str = "ai",
    source: str = "auto",
) -> tuple[int, bool]:
    """Insert match if not already cached. Returns (match_id, is_new)."""
    existing = conn.execute(
        "SELECT id FROM matches WHERE lost_report_id = ? AND found_report_id = ?",
        (lost_report_id, found_report_id),
    ).fetchone()
    if existing:
        return int(existing["id"]), False

    reason_text = "; ".join(reasons)
    cursor = conn.execute(
        """
        INSERT INTO matches (
            lost_report_id, found_report_id, score, text_score, image_score,
            time_score, location_score, reason, reasons_json, method, source,
            status, attempts_used, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'suggested', 0, ?)
        """,
        (
            lost_report_id,
            found_report_id,
            score,
            text_score,
            image_score,
            time_score,
            location_score,
            reason_text,
            json.dumps(reasons),
            method,
            source,
            utc_now_iso(),
        ),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("Failed to insert match record.")
    return int(cursor.lastrowid), True


def get_cached_match_pairs(
    conn: sqlite3.Connection, report_id: int, kind: str
) -> set[int]:
    """Return IDs of opposite reports already matched with report_id."""
    if kind == "lost":
        rows = conn.execute(
            "SELECT found_report_id AS other_id FROM matches WHERE lost_report_id = ?",
            (report_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT lost_report_id AS other_id FROM matches WHERE found_report_id = ?",
            (report_id,),
        ).fetchall()
    return {int(r["other_id"]) for r in rows}


def _row_to_match_public(row: sqlite3.Row, max_attempts: int) -> MatchPublic:
    lost_img = _resolve_image_url(row["lost_image_filename"], row["lost_category"])
    found_img = _resolve_image_url(row["found_image_filename"], row["found_category"])
    reasons = json.loads(row["reasons_json"] or "[]")
    if not reasons and row["reason"]:
        reasons = [row["reason"]]
    return MatchPublic(
        id=row["id"],
        lost_report_id=row["lost_report_id"],
        found_report_id=row["found_report_id"],
        score=row["score"],
        text_score=row["text_score"],
        image_score=row["image_score"],
        time_score=row["time_score"],
        location_score=row["location_score"],
        reason=row["reason"],
        reasons=reasons,
        method=row["method"],
        source=row["source"],
        status=row["status"],
        attempts_used=row["attempts_used"],
        max_attempts=max_attempts,
        created_at=row["created_at"],
        lost_summary=row["lost_summary"],
        found_summary=row["found_summary"],
        lost_location=row["lost_location"],
        found_location=row["found_location"],
        lost_reporter_name=row["lost_reporter_name"],
        found_reporter_name=row["found_reporter_name"],
        lost_image_url=lost_img,
        found_image_url=found_img,
        is_sample=bool(row["lost_is_sample"] or row["found_is_sample"]),
    )


_MATCH_JOIN_SQL = """
SELECT
    m.*,
    l.short_summary AS lost_summary,
    f.short_summary AS found_summary,
    l.location_label AS lost_location,
    f.location_label AS found_location,
    l.reporter_name AS lost_reporter_name,
    f.reporter_name AS found_reporter_name,
    l.image_filename AS lost_image_filename,
    f.image_filename AS found_image_filename,
    l.category AS lost_category,
    f.category AS found_category,
    l.is_sample AS lost_is_sample,
    f.is_sample AS found_is_sample
FROM matches m
JOIN reports l ON l.id = m.lost_report_id
JOIN reports f ON f.id = m.found_report_id
"""


def list_matches(
    conn: sqlite3.Connection, max_attempts: int, reporter_name: str | None = None
) -> list[MatchPublic]:
    """List matches, optionally filtered by reporter name."""
    if reporter_name:
        rows = conn.execute(
            _MATCH_JOIN_SQL
            + " WHERE LOWER(l.reporter_name) = LOWER(?) OR LOWER(f.reporter_name) = LOWER(?)"
            + " ORDER BY m.score DESC, m.id DESC",
            (reporter_name.strip(), reporter_name.strip()),
        ).fetchall()
    else:
        rows = conn.execute(
            _MATCH_JOIN_SQL + " ORDER BY m.score DESC, m.id DESC"
        ).fetchall()
    return [_row_to_match_public(r, max_attempts) for r in rows]


def get_match_context(conn: sqlite3.Connection, match_id: int) -> sqlite3.Row | None:
    """Fetch match joined with lost and found report details (internal use)."""
    return conn.execute(
        """
        SELECT
            m.id AS match_id,
            m.lost_report_id,
            m.found_report_id,
            m.score,
            m.status AS match_status,
            m.attempts_used,
            m.handover_pin_hash,
            m.handover_attempts,
            m.handover_locked,
            l.reporter_name AS lost_reporter_name,
            l.reporter_contact AS lost_reporter_contact,
            l.description AS lost_description,
            l.short_summary AS lost_summary,
            l.location_label AS lost_location,
            l.token_hash AS lost_token_hash,
            l.is_sample AS lost_is_sample,
            f.reporter_name AS found_reporter_name,
            f.reporter_contact AS found_reporter_contact,
            f.description AS found_description,
            f.short_summary AS found_summary,
            f.location_label AS found_location,
            f.private_detail AS found_private_detail,
            f.token_hash AS found_token_hash,
            f.is_sample AS found_is_sample,
            f.category AS found_category,
            f.color AS found_color,
            f.brand AS found_brand,
            f.distinguishing_marks AS found_distinguishing_marks
        FROM matches m
        JOIN reports l ON l.id = m.lost_report_id
        JOIN reports f ON f.id = m.found_report_id
        WHERE m.id = ?
        """,
        (match_id,),
    ).fetchone()


def get_verification_challenge(
    conn: sqlite3.Connection, match_id: int
) -> list[VerificationQuestionItem] | None:
    """Fetch cached verification questions+clues for a match."""
    row = conn.execute(
        "SELECT questions_json FROM verification_challenges WHERE match_id = ?",
        (match_id,),
    ).fetchone()
    if not row:
        return None
    raw = json.loads(row["questions_json"])
    return [VerificationQuestionItem.model_validate(item) for item in raw]


def save_verification_challenge(
    conn: sqlite3.Connection,
    match_id: int,
    questions: list[VerificationQuestionItem],
) -> None:
    """Persist verification questions+clues once per match (never overwrite)."""
    payload = json.dumps([q.model_dump() for q in questions])
    conn.execute(
        """
        INSERT OR IGNORE INTO verification_challenges (match_id, questions_json, created_at)
        VALUES (?, ?, ?)
        """,
        (match_id, payload, utc_now_iso()),
    )


def update_match_attempts(
    conn: sqlite3.Connection, match_id: int, attempts_used: int
) -> None:
    """Update attempt counter on a match."""
    conn.execute(
        "UPDATE matches SET attempts_used = ? WHERE id = ?",
        (attempts_used, match_id),
    )


def insert_notification(
    conn: sqlite3.Connection,
    report_id: int,
    recipient_name: str,
    match_id: int | None,
    event_type: str,
    message: str,
) -> NotificationPublic:
    """Insert an in-app notification tied to a specific report."""
    created_at = utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO notifications (report_id, recipient_name, match_id, event_type, message, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (report_id, recipient_name, match_id, event_type, message, created_at),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("Failed to insert notification record.")
    return NotificationPublic(
        id=int(cursor.lastrowid),
        report_id=report_id,
        recipient_name=recipient_name,
        match_id=match_id,
        event_type=event_type,
        message=message,
        is_read=False,
        created_at=created_at,
    )


def _row_to_notification_public(row: sqlite3.Row) -> NotificationPublic:
    return NotificationPublic(
        id=row["id"],
        report_id=row["report_id"],
        recipient_name=row["recipient_name"],
        match_id=row["match_id"],
        event_type=row["event_type"],
        message=row["message"],
        is_read=bool(row["is_read"]),
        created_at=row["created_at"],
    )


def list_notifications_for_report(
    conn: sqlite3.Connection, report_id: int, limit: int = 50
) -> list[NotificationPublic]:
    """List in-app notifications scoped to the authenticated report."""
    rows = conn.execute(
        """
        SELECT * FROM notifications
        WHERE report_id = ?
        ORDER BY id DESC LIMIT ?
        """,
        (report_id, limit),
    ).fetchall()
    return [_row_to_notification_public(r) for r in rows]


def mark_notification_read_for_report(
    conn: sqlite3.Connection, notification_id: int, report_id: int
) -> bool:
    """Mark a notification as read only if it belongs to report_id."""
    cursor = conn.execute(
        "UPDATE notifications SET is_read = 1 WHERE id = ? AND report_id = ?",
        (notification_id, report_id),
    )
    return cursor.rowcount > 0


def set_handover_pin_hash(
    conn: sqlite3.Connection, match_id: int, pin_hash: str
) -> None:
    """Store SHA-256 hash of the 6-digit handover PIN."""
    conn.execute(
        "UPDATE matches SET handover_pin_hash = ?, handover_attempts = 0, handover_locked = 0 WHERE id = ?",
        (pin_hash, match_id),
    )


def update_handover_attempt(
    conn: sqlite3.Connection, match_id: int, attempts: int, locked: bool
) -> None:
    """Persist failed handover PIN attempt count and lock flag."""
    conn.execute(
        "UPDATE matches SET handover_attempts = ?, handover_locked = ? WHERE id = ?",
        (attempts, 1 if locked else 0, match_id),
    )


def record_event(
    conn: sqlite3.Connection, report_id: int, step: str, detail: str
) -> None:
    """Append an agent workflow event to a report's timeline."""
    conn.execute(
        "INSERT INTO events (report_id, step, detail, created_at) VALUES (?, ?, ?, ?)",
        (report_id, step, detail, utc_now_iso()),
    )


def list_events_for_report(
    conn: sqlite3.Connection, report_id: int
) -> list[TimelineEventPublic]:
    """Return chronological agent workflow events for a report."""
    rows = conn.execute(
        "SELECT id, report_id, step, detail, created_at FROM events WHERE report_id = ? ORDER BY id ASC",
        (report_id,),
    ).fetchall()
    return [
        TimelineEventPublic(
            id=r["id"],
            report_id=r["report_id"],
            step=r["step"],
            detail=r["detail"],
            created_at=r["created_at"],
        )
        for r in rows
    ]


def browse_reports(
    conn: sqlite3.Connection,
    kind: str | None = None,
    category: str | None = None,
    q: str | None = None,
    city: str | None = None,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 12,
) -> tuple[list[BrowseItemPublic], int]:
    """Return paginated, privacy-safe public browse items (excluding returned/closed)."""
    clauses: list[str] = ["status NOT IN ('returned', 'closed')"]
    params: list[object] = []

    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if q:
        clauses.append("(LOWER(short_summary) LIKE ? OR LOWER(description) LIKE ?)")
        pattern = f"%{q.lower()}%"
        params.extend([pattern, pattern])
    if city:
        clauses.append("(LOWER(COALESCE(city, '')) LIKE ? OR LOWER(place) LIKE ?)")
        c_pat = f"%{city.lower()}%"
        params.extend([c_pat, c_pat])

    where_sql = f"WHERE {' AND '.join(clauses)}"
    total_row = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM reports {where_sql}", tuple(params)
    ).fetchone()
    total = int(total_row["cnt"]) if total_row else 0

    order_dir = "ASC" if sort == "oldest" else "DESC"
    offset = (page - 1) * page_size
    rows = conn.execute(
        f"""
        SELECT id, kind, category, short_summary, place, city, location_label,
               occurred_at, image_filename, is_sample, status
        FROM reports
        {where_sql}
        ORDER BY occurred_at {order_dir}, id {order_dir}
        LIMIT ? OFFSET ?
        """,
        (*params, page_size, offset),
    ).fetchall()

    items: list[BrowseItemPublic] = []
    for r in rows:
        img_url = _resolve_image_url(r["image_filename"], r["category"])
        items.append(
            BrowseItemPublic(
                id=r["id"],
                kind=r["kind"],
                category=r["category"],
                short_summary=_public_summary(r),
                place=r["place"],
                city=r["city"],
                location_label=r["location_label"],
                occurred_at=r["occurred_at"],
                has_image=bool(img_url),
                thumbnail_url=img_url,
                is_sample=bool(r["is_sample"]),
                status=r["status"],
            )
        )
    return items, total


def get_browse_detail(
    conn: sqlite3.Connection, report_id: int
) -> BrowseDetailPublic | None:
    """Return privacy-safe public detail view for a single report."""
    r = conn.execute(
        """
        SELECT id, kind, category, short_summary, city, place, occurred_at,
               image_filename, is_sample, status
        FROM reports
        WHERE id = ? AND status NOT IN ('returned', 'closed')
        """,
        (report_id,),
    ).fetchone()
    if r is None:
        return None
    summary = _public_summary(r)
    return BrowseDetailPublic(
        id=r["id"],
        kind=r["kind"],
        category=r["category"],
        title=summary,
        short_summary=summary,
        city=r["city"],
        place=r["place"],
        occurred_at=r["occurred_at"],
        image_url=_resolve_image_url(r["image_filename"], r["category"]),
        is_sample=bool(r["is_sample"]),
        status=r["status"],
    )


def get_stats(conn: sqlite3.Connection) -> StatsResponse:
    """Return aggregate counts of reports, matches, and returned items in one query."""
    row = conn.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM reports) AS reports_count,
            (SELECT COUNT(*) FROM matches) AS matches_count,
            (SELECT COUNT(*) FROM matches WHERE status = 'returned') AS recovered_count
        """
    ).fetchone()
    if row is None:
        return StatsResponse(reports_count=0, matches_count=0, recovered_count=0)
    return StatsResponse(
        reports_count=int(row["reports_count"]),
        matches_count=int(row["matches_count"]),
        recovered_count=int(row["recovered_count"]),
    )
