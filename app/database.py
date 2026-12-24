"""Database configuration supporting Supabase PostgreSQL (production/Vercel) and SQLite (local/tests)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from app.auth import hash_password, is_production
from app.storage import put_bytes

BASE_DIR = Path(__file__).resolve().parent.parent
_INITIALIZED_TARGETS: set[str] = set()

_TABLES_WITH_ID = {
    "users",
    "groups",
    "notices",
    "materials",
    "assessments",
    "questions",
    "mock_payments",
    "attempts",
    "enquiries",
    "courses",
    "mentors",
    "track_records",
    "otp_codes",
    "audit_logs",
    "doubts",
    "doubt_replies",
    "privacy_requests",
    "coupons",
    "certificates",
    "qotd_questions",
    "flashcard_decks",
    "fee_records",
}


def get_database_url() -> str:
    """Return PostgreSQL connection string (Supabase DATABASE_URL) if configured."""
    url = (
        os.environ.get("DATABASE_URL", "").strip()
        or os.environ.get("SUPABASE_DB_URL", "").strip()
    )
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def is_postgres() -> bool:
    """Return True when running against PostgreSQL instead of local SQLite."""
    return bool(get_database_url())


def get_db_path() -> Path:
    """Return configured SQLite database path for local/test mode."""
    return Path(os.environ.get("SM_DB_PATH", str(BASE_DIR / "student_mission.db")))


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class _CompatRow(dict):
    """Dictionary row that also supports integer positional indexing like sqlite3.Row."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _qmark_to_percent(sql: str) -> str:
    """Convert SQLite '?' placeholders outside single-quoted literals to Postgres '%s'."""
    out: list[str] = []
    in_single = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PgCursor:
    """Wrapper around psycopg cursor offering sqlite3-compatible API."""

    def __init__(self, raw_cursor: Any) -> None:
        self._cur = raw_cursor
        self.lastrowid: Optional[int] = None

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount or 0)

    def fetchone(self) -> Optional[_CompatRow]:
        row = self._cur.fetchone()
        if row is None:
            return None
        return _CompatRow(row)

    def fetchall(self) -> list[_CompatRow]:
        return [_CompatRow(r) for r in self._cur.fetchall()]


class _PgConnection:
    """Wrapper around psycopg connection offering sqlite3-compatible API."""

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, sql: str, params: tuple | list = ()) -> _PgCursor:
        pg_sql = _qmark_to_percent(sql)
        cur = self._conn.cursor()

        m = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)", pg_sql, re.IGNORECASE)
        needs_id = (
            m is not None
            and m.group(1).lower() in _TABLES_WITH_ID
            and "RETURNING" not in pg_sql.upper()
            and "ON CONFLICT" not in pg_sql.upper()
        )
        if needs_id:
            pg_sql = f"{pg_sql.rstrip().rstrip(';')} RETURNING id"

        cur.execute(pg_sql, tuple(params))
        wrapped = _PgCursor(cur)
        if needs_id:
            inserted = cur.fetchone()
            if inserted and "id" in inserted:
                wrapped.lastrowid = int(inserted["id"])
        return wrapped

    def executemany(self, sql: str, seq_of_params: list[tuple] | tuple[tuple, ...]) -> None:
        pg_sql = _qmark_to_percent(sql)
        cur = self._conn.cursor()
        cur.executemany(pg_sql, seq_of_params)

    def executescript(self, ddl_script: str) -> None:
        cur = self._conn.cursor()
        for stmt in ddl_script.split(";"):
            clean = stmt.strip()
            if clean:
                cur.execute(clean)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def get_connection() -> Any:
    """Open a Supabase PostgreSQL connection (when DATABASE_URL is set) or SQLite connection."""
    db_url = get_database_url()
    if db_url:
        import psycopg
        from psycopg.rows import dict_row

        raw = psycopg.connect(
            db_url,
            row_factory=dict_row,
            prepare_threshold=None,
            connect_timeout=10,
        )
        return _PgConnection(raw)

    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def _current_target_key() -> str:
    return get_database_url() or str(get_db_path())


def get_db() -> Iterator[Any]:
    """FastAPI dependency yielding a DB connection after ensuring schema initialization."""
    target = _current_target_key()
    if target not in _INITIALIZED_TARGETS:
        init_db()
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin', 'student')),
    is_active INTEGER NOT NULL DEFAULT 1,
    token_version INTEGER NOT NULL DEFAULT 1,
    consent_accepted INTEGER NOT NULL DEFAULT 0,
    consent_at TEXT NOT NULL DEFAULT '',
    consent_version TEXT NOT NULL DEFAULT '',
    is_minor_guardian_consent INTEGER NOT NULL DEFAULT 0,
    show_on_leaderboard INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_groups (
    student_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    PRIMARY KEY (student_id, group_id),
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('normal', 'urgent')),
    target_all INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS notice_groups (
    notice_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    PRIMARY KEY (notice_id, group_id),
    FOREIGN KEY (notice_id) REFERENCES notices(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    subject TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    original_filename TEXT NOT NULL DEFAULT '',
    external_url TEXT NOT NULL DEFAULT '',
    target_all INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS material_groups (
    material_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    PRIMARY KEY (material_id, group_id),
    FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL CHECK(type IN ('quiz', 'mock_test')),
    time_limit_minutes INTEGER NOT NULL CHECK(time_limit_minutes > 0),
    negative_marking REAL NOT NULL DEFAULT 0.0,
    allow_retakes INTEGER NOT NULL DEFAULT 1,
    price_inr INTEGER NOT NULL DEFAULT 0,
    qr_image_path TEXT NOT NULL DEFAULT '',
    upi_id TEXT NOT NULL DEFAULT '',
    target_all INTEGER NOT NULL DEFAULT 1,
    is_published INTEGER NOT NULL DEFAULT 1,
    shuffle_questions INTEGER NOT NULL DEFAULT 0,
    anti_cheat_enabled INTEGER NOT NULL DEFAULT 0,
    max_tab_switches INTEGER NOT NULL DEFAULT 3,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS assessment_groups (
    assessment_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    PRIMARY KEY (assessment_id, group_id),
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL,
    question_text TEXT NOT NULL,
    option_a TEXT NOT NULL,
    option_b TEXT NOT NULL,
    option_c TEXT NOT NULL,
    option_d TEXT NOT NULL,
    correct_option TEXT NOT NULL CHECK(correct_option IN ('A', 'B', 'C', 'D')),
    marks REAL NOT NULL DEFAULT 1.0,
    explanation TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    ai_hint TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mock_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    assessment_id INTEGER NOT NULL,
    amount_inr INTEGER NOT NULL,
    original_amount_inr INTEGER NOT NULL DEFAULT 0,
    coupon_code TEXT NOT NULL DEFAULT '',
    utr_number TEXT NOT NULL,
    screenshot_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected')),
    admin_note TEXT NOT NULL DEFAULT '',
    reviewed_by INTEGER,
    reviewed_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    assessment_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    submitted_at TEXT NOT NULL DEFAULT '',
    score REAL NOT NULL DEFAULT 0.0,
    total_marks REAL NOT NULL DEFAULT 0.0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    unanswered_count INTEGER NOT NULL DEFAULT 0,
    tab_switches INTEGER NOT NULL DEFAULT 0,
    anti_cheat_log TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'in_progress' CHECK(status IN ('in_progress', 'submitted', 'timed_out')),
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    attempt_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    selected_option TEXT,
    is_correct INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (attempt_id, question_id),
    FOREIGN KEY (attempt_id) REFERENCES attempts(id) ON DELETE CASCADE,
    FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS enquiries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    target_program TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'Offline',
    message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    admin_note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    target_audience TEXT NOT NULL,
    duration TEXT NOT NULL,
    mode TEXT NOT NULL,
    timing TEXT NOT NULL,
    highlights TEXT NOT NULL,
    badge TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS site_settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    institute_name TEXT NOT NULL,
    tagline TEXT NOT NULL,
    announcement_text TEXT NOT NULL,
    phone TEXT NOT NULL,
    whatsapp TEXT NOT NULL,
    email TEXT NOT NULL,
    address TEXT NOT NULL,
    timings TEXT NOT NULL,
    teacher_name TEXT NOT NULL,
    teacher_title TEXT NOT NULL,
    teacher_qualification TEXT NOT NULL,
    teacher_experience TEXT NOT NULL,
    teacher_bio TEXT NOT NULL,
    teacher_achievements TEXT NOT NULL,
    teacher_photo_path TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS mentors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role_badge TEXT NOT NULL,
    qualification TEXT NOT NULL,
    bio TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS track_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    badge TEXT NOT NULL,
    title_name TEXT NOT NULL,
    description TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS rate_limits (
    key TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS otp_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN ('register', 'reset_password')),
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS revision_bookmarks (
    student_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    bookmarked INTEGER NOT NULL DEFAULT 0,
    mastered INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (student_id, question_id),
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS doubts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    group_id INTEGER,
    subject TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    image_path TEXT NOT NULL DEFAULT '',
    ai_hint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS doubt_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doubt_id INTEGER NOT NULL,
    author_id INTEGER,
    author_role TEXT NOT NULL CHECK(author_role IN ('admin', 'student')),
    body TEXT NOT NULL,
    image_path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (doubt_id) REFERENCES doubts(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS privacy_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    request_type TEXT NOT NULL CHECK(request_type IN ('deletion', 'correction', 'grievance')),
    details TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'in_review', 'completed', 'rejected')),
    admin_note TEXT NOT NULL DEFAULT '',
    resolved_by INTEGER,
    resolved_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (resolved_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS coupons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    discount_percent INTEGER NOT NULL CHECK(discount_percent >= 1 AND discount_percent <= 100),
    max_uses INTEGER NOT NULL DEFAULT 0,
    used_count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL DEFAULT '',
    assessment_id INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS certificates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    student_id INTEGER NOT NULL,
    assessment_id INTEGER NOT NULL,
    attempt_id INTEGER NOT NULL UNIQUE,
    student_name TEXT NOT NULL,
    assessment_title TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 0.0,
    total_marks REAL NOT NULL DEFAULT 0.0,
    percentage REAL NOT NULL DEFAULT 0.0,
    rank INTEGER,
    issued_at TEXT NOT NULL,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE,
    FOREIGN KEY (attempt_id) REFERENCES attempts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scholarship_campaign (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    is_active INTEGER NOT NULL DEFAULT 1,
    badge_text TEXT NOT NULL,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL,
    exam_date_iso TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL DEFAULT 45,
    mode TEXT NOT NULL DEFAULT 'Online on Student Mission 2.0 Portal',
    syllabus_items TEXT NOT NULL DEFAULT '[]',
    prizes TEXT NOT NULL DEFAULT '[]',
    reward_coupon_hint TEXT NOT NULL DEFAULT '',
    registration_note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS qotd_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    q_date TEXT NOT NULL UNIQUE,
    question_text TEXT NOT NULL,
    option_a TEXT NOT NULL,
    option_b TEXT NOT NULL,
    option_c TEXT NOT NULL,
    option_d TEXT NOT NULL,
    correct_option TEXT NOT NULL CHECK(correct_option IN ('A', 'B', 'C', 'D')),
    explanation TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    bonus_xp INTEGER NOT NULL DEFAULT 15,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS qotd_answers (
    qotd_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    selected_option TEXT NOT NULL CHECK(selected_option IN ('A', 'B', 'C', 'D')),
    is_correct INTEGER NOT NULL DEFAULT 0,
    answered_at TEXT NOT NULL,
    PRIMARY KEY (qotd_id, student_id),
    FOREIGN KEY (qotd_id) REFERENCES qotd_questions(id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS flashcard_decks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    owner_role TEXT NOT NULL CHECK(owner_role IN ('admin', 'student')),
    title TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    exam_level TEXT NOT NULL DEFAULT '',
    target_all INTEGER NOT NULL DEFAULT 0,
    cards_json TEXT NOT NULL DEFAULT '[]',
    formula_sheet TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fee_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT NOT NULL UNIQUE,
    student_id INTEGER NOT NULL,
    month_label TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT 'Monthly Tuition Fee',
    amount_due INTEGER NOT NULL,
    amount_paid INTEGER NOT NULL DEFAULT 0,
    due_date TEXT NOT NULL DEFAULT '',
    payment_mode TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'due' CHECK(status IN ('due', 'partial', 'paid')),
    notes TEXT NOT NULL DEFAULT '',
    paid_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fee_records_student ON fee_records (student_id, status);
CREATE INDEX IF NOT EXISTS idx_flashcard_decks_owner ON flashcard_decks (owner_id, target_all);

CREATE INDEX IF NOT EXISTS idx_rate_limits_key_time ON rate_limits (key, created_at);
CREATE INDEX IF NOT EXISTS idx_otp_codes_lookup ON otp_codes (LOWER(email), purpose, consumed);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs (id);
CREATE INDEX IF NOT EXISTS idx_doubts_group_status ON doubts (group_id, status);
CREATE INDEX IF NOT EXISTS idx_doubt_replies_doubt ON doubt_replies (doubt_id);
CREATE INDEX IF NOT EXISTS idx_privacy_requests_status ON privacy_requests (status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mock_payments_active_utr ON mock_payments (LOWER(utr_number)) WHERE status IN ('pending', 'approved');
CREATE UNIQUE INDEX IF NOT EXISTS idx_attempts_active ON attempts (student_id, assessment_id) WHERE status = 'in_progress';
"""

POSTGRES_SCHEMA_SQL = (
    SQLITE_SCHEMA_SQL
    .replace("INTEGER PRIMARY KEY AUTOINCREMENT", "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    .replace(" REAL ", " DOUBLE PRECISION ")
)


def _seed_sample_qr_svg() -> str:
    """Create and persist a sample UPI QR SVG for seeded paid mock test."""
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 220" width="220" height="220">
  <rect width="220" height="220" rx="14" fill="#ffffff" stroke="#e2e8f0" stroke-width="2"/>
  <rect x="18" y="18" width="56" height="56" rx="6" fill="none" stroke="#0f172a" stroke-width="8"/>
  <rect x="34" y="34" width="24" height="24" rx="2" fill="#0f172a"/>
  <rect x="146" y="18" width="56" height="56" rx="6" fill="none" stroke="#0f172a" stroke-width="8"/>
  <rect x="162" y="34" width="24" height="24" rx="2" fill="#0f172a"/>
  <rect x="18" y="146" width="56" height="56" rx="6" fill="none" stroke="#0f172a" stroke-width="8"/>
  <rect x="34" y="162" width="24" height="24" rx="2" fill="#0f172a"/>
  <g fill="#0f172a">
    <rect x="92" y="22" width="12" height="12"/><rect x="112" y="22" width="12" height="12"/>
    <rect x="92" y="42" width="24" height="12"/><rect x="124" y="42" width="12" height="24"/>
    <rect x="22" y="92" width="12" height="24"/><rect x="44" y="92" width="24" height="12"/>
    <rect x="82" y="82" width="56" height="56" rx="8" fill="#1e3a8a"/>
    <text x="110" y="114" font-family="Arial, sans-serif" font-size="14" font-weight="bold" fill="#fbbf24" text-anchor="middle">SM 2.0</text>
    <rect x="148" y="92" width="24" height="12"/><rect x="184" y="92" width="16" height="32"/>
    <rect x="148" y="114" width="16" height="20"/><rect x="92" y="152" width="16" height="16"/>
    <rect x="116" y="148" width="24" height="12"/><rect x="150" y="152" width="20" height="20"/>
    <rect x="178" y="152" width="22" height="12"/><rect x="92" y="178" width="32" height="16"/>
    <rect x="136" y="178" width="18" height="20"/><rect x="166" y="176" width="34" height="22"/>
  </g>
</svg>"""
    rel = "qrs/sample-mock-qr.svg"
    put_bytes(rel, svg.encode("utf-8"), content_type="image/svg+xml")
    return rel


def init_db() -> None:
    """Create tables and seed initial admin, courses, and optional demo content."""
    conn = get_connection()
    pg = is_postgres()
    try:
        if pg:
            # Transaction-level lock works safely with Supabase Transaction Pooler (PgBouncer port 6543)
            conn.execute("SELECT pg_advisory_xact_lock(202602)")
            conn.executescript(POSTGRES_SCHEMA_SQL)
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 1")
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS consent_accepted INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS consent_at TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS consent_version TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_minor_guardian_consent INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS show_on_leaderboard INTEGER NOT NULL DEFAULT 1")
            conn.execute("ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'new'")
            conn.execute("ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS admin_note TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS updated_at TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE questions ADD COLUMN IF NOT EXISTS ai_hint TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE questions ADD COLUMN IF NOT EXISTS topic TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE doubts ADD COLUMN IF NOT EXISTS ai_hint TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS shuffle_questions INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS anti_cheat_enabled INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS max_tab_switches INTEGER NOT NULL DEFAULT 3")
            conn.execute("ALTER TABLE attempts ADD COLUMN IF NOT EXISTS tab_switches INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE attempts ADD COLUMN IF NOT EXISTS anti_cheat_log TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE mock_payments ADD COLUMN IF NOT EXISTS original_amount_inr INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE mock_payments ADD COLUMN IF NOT EXISTS coupon_code TEXT NOT NULL DEFAULT ''")
        else:
            conn.executescript(SQLITE_SCHEMA_SQL)
            user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "token_version" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1")
            if "consent_accepted" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN consent_accepted INTEGER NOT NULL DEFAULT 0")
            if "consent_at" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN consent_at TEXT NOT NULL DEFAULT ''")
            if "consent_version" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN consent_version TEXT NOT NULL DEFAULT ''")
            if "is_minor_guardian_consent" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN is_minor_guardian_consent INTEGER NOT NULL DEFAULT 0")
            if "show_on_leaderboard" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN show_on_leaderboard INTEGER NOT NULL DEFAULT 1")
            enq_cols = {r[1] for r in conn.execute("PRAGMA table_info(enquiries)").fetchall()}
            if "status" not in enq_cols:
                conn.execute("ALTER TABLE enquiries ADD COLUMN status TEXT NOT NULL DEFAULT 'new'")
            if "admin_note" not in enq_cols:
                conn.execute("ALTER TABLE enquiries ADD COLUMN admin_note TEXT NOT NULL DEFAULT ''")
            if "updated_at" not in enq_cols:
                conn.execute("ALTER TABLE enquiries ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
            q_cols = {r[1] for r in conn.execute("PRAGMA table_info(questions)").fetchall()}
            if "ai_hint" not in q_cols:
                conn.execute("ALTER TABLE questions ADD COLUMN ai_hint TEXT NOT NULL DEFAULT ''")
            dbt_cols = {r[1] for r in conn.execute("PRAGMA table_info(doubts)").fetchall()}
            if "ai_hint" not in dbt_cols:
                conn.execute("ALTER TABLE doubts ADD COLUMN ai_hint TEXT NOT NULL DEFAULT ''")
            if "topic" not in q_cols:
                conn.execute("ALTER TABLE questions ADD COLUMN topic TEXT NOT NULL DEFAULT ''")
            as_cols = {r[1] for r in conn.execute("PRAGMA table_info(assessments)").fetchall()}
            if "shuffle_questions" not in as_cols:
                conn.execute("ALTER TABLE assessments ADD COLUMN shuffle_questions INTEGER NOT NULL DEFAULT 0")
            if "anti_cheat_enabled" not in as_cols:
                conn.execute("ALTER TABLE assessments ADD COLUMN anti_cheat_enabled INTEGER NOT NULL DEFAULT 0")
            if "max_tab_switches" not in as_cols:
                conn.execute("ALTER TABLE assessments ADD COLUMN max_tab_switches INTEGER NOT NULL DEFAULT 3")
            att_cols = {r[1] for r in conn.execute("PRAGMA table_info(attempts)").fetchall()}
            if "tab_switches" not in att_cols:
                conn.execute("ALTER TABLE attempts ADD COLUMN tab_switches INTEGER NOT NULL DEFAULT 0")
            if "anti_cheat_log" not in att_cols:
                conn.execute("ALTER TABLE attempts ADD COLUMN anti_cheat_log TEXT NOT NULL DEFAULT ''")
            mp_cols = {r[1] for r in conn.execute("PRAGMA table_info(mock_payments)").fetchall()}
            if "original_amount_inr" not in mp_cols:
                conn.execute("ALTER TABLE mock_payments ADD COLUMN original_amount_inr INTEGER NOT NULL DEFAULT 0")
            if "coupon_code" not in mp_cols:
                conn.execute("ALTER TABLE mock_payments ADD COLUMN coupon_code TEXT NOT NULL DEFAULT ''")

        now = utc_now_iso()

        # Seed default Admin and optional demo data
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            admin_email = os.environ.get("SM_ADMIN_EMAIL", "admin@studentmission.in").strip().lower()
            admin_password = os.environ.get("SM_ADMIN_PASSWORD", "").strip()
            if not admin_password:
                if is_production():
                    raise RuntimeError("SM_ADMIN_PASSWORD must be set before initializing production database.")
                admin_password = "Admin@123"
            admin_cur = conn.execute(
                "INSERT INTO users (name, email, phone, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, 'admin', 1, ?)",
                ("Director Admin", admin_email, "9800000001", hash_password(admin_password), now),
            )
            admin_id = admin_cur.lastrowid

            seed_demo_env = os.environ.get("SM_SEED_DEMO_DATA", "").strip().lower()
            seed_demo = (
                seed_demo_env in ("true", "1", "yes")
                if seed_demo_env
                else (not is_production())
            )
            if seed_demo:
                s1_cur = conn.execute(
                    "INSERT INTO users (name, email, phone, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, 'student', 1, ?)",
                    ("Aarav Sharma", "student@studentmission.in", "9800000002", hash_password("Student@123"), now),
                )
                s1_id = s1_cur.lastrowid

                s2_cur = conn.execute(
                    "INSERT INTO users (name, email, phone, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, 'student', 1, ?)",
                    ("Priya Verma", "priya@studentmission.in", "9800000003", hash_password("Student@123"), now),
                )
                s2_id = s2_cur.lastrowid

                g1_id = conn.execute(
                    "INSERT INTO groups (name, description, created_at) VALUES (?, ?, ?)",
                    ("Foundation Batch (6th-10th)", "School foundation & Olympiad strong fundamentals batch", now),
                ).lastrowid
                g2_id = conn.execute(
                    "INSERT INTO groups (name, description, created_at) VALUES (?, ?, ?)",
                    ("Competitive Target Batch", "SSC, Banking, Railway & State Govt exam preparation", now),
                ).lastrowid
                conn.execute(
                    "INSERT INTO groups (name, description, created_at) VALUES (?, ?, ?)",
                    ("Navodaya & Sainik Entrance", "Dedicated entrance preparation for Classes 6 & 9", now),
                )

                conn.execute("INSERT INTO student_groups (student_id, group_id) VALUES (?, ?)", (s1_id, g1_id))
                conn.execute("INSERT INTO student_groups (student_id, group_id) VALUES (?, ?)", (s2_id, g2_id))

                conn.execute(
                    "INSERT INTO notices (title, body, priority, target_all, created_by, created_at) VALUES (?, ?, 'urgent', 1, ?, ?)",
                    (
                        "Welcome to Student Mission 2.0 Portal",
                        "All students can now access batch-specific study notes, timed quizzes, and paid mock test series directly from their portal.",
                        admin_id,
                        now,
                    ),
                )
                n2_id = conn.execute(
                    "INSERT INTO notices (title, body, priority, target_all, created_by, created_at) VALUES (?, ?, 'normal', 0, ?, ?)",
                    (
                        "Foundation Batch Weekly Math Doubt Clinic",
                        "Extra problem-solving session for Foundation (6th-10th) students this Saturday at 4:00 PM in Hall B.",
                        admin_id,
                        now,
                    ),
                ).lastrowid
                conn.execute("INSERT INTO notice_groups (notice_id, group_id) VALUES (?, ?)", (n2_id, g1_id))

                sample_mat_bytes = (
                    "STUDENT MISSION 2.0 - FOUNDATION FORMULA HANDBOOK\n"
                    "=================================================\n"
                    "1. Algebraic Identities: (a+b)^2 = a^2 + 2ab + b^2\n"
                    "2. Pythagoras Theorem: a^2 + b^2 = c^2\n"
                    "3. Simple Interest: SI = (P * R * T) / 100\n"
                    "4. Speed = Distance / Time\n"
                ).encode("utf-8")
                mat_rel = "materials/foundation-formula-sheet.txt"
                put_bytes(mat_rel, sample_mat_bytes, content_type="text/plain")

                m1_id = conn.execute(
                    "INSERT INTO materials (title, subject, description, file_path, original_filename, external_url, target_all, created_by, created_at) VALUES (?, ?, ?, ?, ?, '', 0, ?, ?)",
                    (
                        "Foundation Quick Formula Sheet",
                        "Mathematics",
                        "Essential algebra, geometry, and arithmetic formulas for Foundation Batch.",
                        mat_rel,
                        "foundation-formula-sheet.txt",
                        admin_id,
                        now,
                    ),
                ).lastrowid
                conn.execute("INSERT INTO material_groups (material_id, group_id) VALUES (?, ?)", (m1_id, g1_id))

                quiz_id = conn.execute(
                    """INSERT INTO assessments
                    (title, description, type, time_limit_minutes, negative_marking, allow_retakes, price_inr, qr_image_path, upi_id, target_all, is_published, created_by, created_at)
                    VALUES (?, ?, 'quiz', 5, 0.0, 1, 0, '', '', 1, 1, ?, ?)""",
                    (
                        "General Aptitude & Math Quick Quiz",
                        "5-minute timed warmup quiz covering speed math, reasoning, and basic science.",
                        admin_id,
                        now,
                    ),
                ).lastrowid

                quiz_questions = [
                    ("If a train travels 180 km in 3 hours, what is its average speed?", "45 km/h", "55 km/h", "60 km/h", "75 km/h", "C", 2.0, "Speed = 180 / 3 = 60 km/h."),
                    ("What is 25% of 240?", "48", "60", "64", "72", "B", 2.0, "25% is 1/4th, and 240 / 4 = 60."),
                    ("Which gas makes up the largest percentage of Earth's atmosphere?", "Oxygen", "Carbon Dioxide", "Nitrogen", "Argon", "C", 2.0, "Nitrogen accounts for roughly 78% of Earth's atmosphere."),
                    ("Find the next number in the series: 2, 6, 12, 20, 30, ?", "36", "40", "42", "44", "C", 2.0, "Differences are +4, +6, +8, +10, so next is 30 + 12 = 42."),
                ]
                for idx, q in enumerate(quiz_questions, start=1):
                    conn.execute(
                        """INSERT INTO questions
                        (assessment_id, question_text, option_a, option_b, option_c, option_d, correct_option, marks, explanation, sort_order)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (quiz_id, q[0], q[1], q[2], q[3], q[4], q[5], q[6], q[7], idx),
                    )

                qr_rel = _seed_sample_qr_svg()
                mock_id = conn.execute(
                    """INSERT INTO assessments
                    (title, description, type, time_limit_minutes, negative_marking, allow_retakes, price_inr, qr_image_path, upi_id, target_all, is_published, created_by, created_at)
                    VALUES (?, ?, 'mock_test', 15, 0.25, 1, 99, ?, 'studentmission@upi', 1, 1, ?, ?)""",
                    (
                        "All-India Competitive Full Mock Test #1",
                        "Exam-level timed mock test with negative marking. Pay once via QR and take unlimited attempts after Admin approval.",
                        qr_rel,
                        admin_id,
                        now,
                    ),
                ).lastrowid

                mock_questions = [
                    ("A sum of ₹2,000 earns 10% simple interest per annum. Total interest after 3 years is:", "₹400", "₹500", "₹600", "₹650", "C", 4.0, "SI = (2000 * 10 * 3) / 100 = ₹600."),
                    ("Who was the Chairman of the Drafting Committee of the Indian Constitution?", "Dr. Rajendra Prasad", "Dr. B. R. Ambedkar", "Jawaharlal Nehru", "Sardar Patel", "B", 4.0, "Dr. B. R. Ambedkar chaired the Drafting Committee."),
                    ("If A:B = 2:3 and B:C = 4:5, then A:B:C is:", "8:12:15", "6:12:15", "8:10:15", "4:6:10", "A", 4.0, "Multiply first by 4 (8:12) and second by 3 (12:15) -> 8:12:15."),
                    ("Which organelle is known as the powerhouse of the cell?", "Ribosome", "Golgi Body", "Mitochondria", "Nucleus", "C", 4.0, "Mitochondria produce ATP energy for cellular functions."),
                    ("The HCF of 36 and 84 is:", "6", "12", "18", "24", "B", 4.0, "36 = 12*3 and 84 = 12*7, so HCF = 12."),
                ]
                for idx, q in enumerate(mock_questions, start=1):
                    conn.execute(
                        """INSERT INTO questions
                        (assessment_id, question_text, option_a, option_b, option_c, option_d, correct_option, marks, explanation, sort_order)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (mock_id, q[0], q[1], q[2], q[3], q[4], q[5], q[6], q[7], idx),
                    )

        # Seed Courses (Strictly NO 11th/12th and NO Crash Courses)
        if conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 0:
            seeded_courses = [
                (
                    "Foundation Mastery (Classes 6th–8th)",
                    "Foundation",
                    "Classes 6th, 7th & 8th",
                    "Full Academic Year (10 Months)",
                    "Offline & Hybrid",
                    "Evening: 4:00 PM – 6:00 PM",
                    json.dumps(["Concept-first Math & Science", "Olympiad & NTSE early prep", "Weekly progress tracking", "Dedicated doubt clinic"]),
                    "Most Popular",
                ),
                (
                    "Board & Olympiad Foundation (Classes 9th–10th)",
                    "Foundation",
                    "Classes 9th & 10th",
                    "Full Academic Year (10 Months)",
                    "Offline & Hybrid",
                    "Evening: 5:30 PM – 7:30 PM",
                    json.dumps(["Complete NCERT + Reference mastery", "Weekly chapter tests", "Personal mentor feedback", "Parent progress reports"]),
                    "Top Results",
                ),
                (
                    "Navodaya & Sainik School Entrance Batch",
                    "Entrance",
                    "Classes 5th & 8th Aspirants",
                    "8 Months Structured Program",
                    "Offline & Online",
                    "Morning: 7:30 AM – 9:30 AM",
                    json.dumps(["Mental Ability & Reasoning drills", "OMR & speed accuracy training", "Full-length mock test series", "Previous years paper analysis"]),
                    "High Selection",
                ),
                (
                    "SSC, Railway & State Govt Target Batch",
                    "Competitive",
                    "Graduates & Competitive Aspirants",
                    "6–9 Months Comprehensive",
                    "Offline & Online",
                    "Morning: 9:30 AM – 12:30 PM",
                    json.dumps(["Quantitative Aptitude shortcuts", "Reasoning, English & GK/GS", "Daily timed quizzes on portal", "Paid All-India Mock Test series"]),
                    "Career Track",
                ),
                (
                    "Banking & Quantitative Aptitude Special",
                    "Competitive",
                    "IBPS, SBI & Insurance Aspirants",
                    "6 Months Dedicated Batch",
                    "Hybrid",
                    "Afternoon: 2:00 PM – 4:30 PM",
                    json.dumps(["DI & high-level puzzles", "Speed math & time management", "Sectional timed tests", "Interview & GD mentorship"]),
                    "Focused Batch",
                ),
            ]
            conn.executemany(
                """INSERT INTO courses
                (title, category, target_audience, duration, mode, timing, highlights, badge, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                seeded_courses,
            )

        # Seed Site Settings (Campus & Helpline + Solo Educator Bio & Achievements)
        if conn.execute("SELECT COUNT(*) FROM site_settings").fetchone()[0] == 0:
            conn.execute(
                """INSERT INTO site_settings (
                    id, institute_name, tagline, announcement_text,
                    phone, whatsapp, email, address, timings,
                    teacher_name, teacher_title, teacher_qualification, teacher_experience,
                    teacher_bio, teacher_achievements, teacher_photo_path
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')""",
                (
                    "Student Mission 2.0",
                    "Disciplined Mentorship, Timed Practice & Real Exam Readiness",
                    "New Foundation (6th–10th), Navodaya/Sainik & Competitive Target Batches — Book your Free Demo Class!",
                    "+91 98000 00001",
                    "919800000001",
                    "admissions@studentmission.in",
                    "2nd Floor, Mission Knowledge Tower, Main Market Road",
                    "Mon – Sat: 7:30 AM – 7:30 PM",
                    "Rajesh Kumar",
                    "Founder & Lead Educator — Student Mission 2.0",
                    "M.Sc. Mathematics, B.Ed.",
                    "9+ Years Teaching & Exam Mentorship",
                    "Dedicated solo mentor personally guiding every batch with concept-first classroom teaching, weekly timed drills, and individual doubt-clearing support.",
                    json.dumps([
                        "Mentored 500+ students across Foundation & Competitive Exams",
                        "50+ Navodaya & Sainik School selections",
                        "Creator of Student Mission 2.0 Timed Quiz & Mock Test Series",
                        "Consistent 95%+ student satisfaction & parent feedback",
                    ]),
                ),
            )

        # Seed Mentors (Editable by Admin)
        if conn.execute("SELECT COUNT(*) FROM mentors").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO mentors (name, role_badge, qualification, bio, is_active) VALUES (?, ?, ?, ?, 1)",
                [
                    (
                        "Rajesh Kumar",
                        "Lead Educator • Math, Science & Aptitude",
                        "M.Sc. Mathematics, B.Ed. • 9+ Years Experience",
                        "Personally leads all Foundation, Navodaya/Sainik, and Competitive target batches with structured notes and timed mock analysis.",
                    ),
                ],
            )

        # Seed Open Scholarship Test Campaign (Editable by Admin)
        if conn.execute("SELECT COUNT(*) FROM scholarship_campaign").fetchone()[0] == 0:
            default_dt = "2027-01-10T10:00:00+05:30"
            conn.execute(
                """INSERT INTO scholarship_campaign (
                    id, is_active, badge_text, title, subtitle, exam_date_iso,
                    duration_minutes, mode, syllabus_items, prizes, reward_coupon_hint,
                    registration_note, updated_at
                ) VALUES (1, 1, ?, ?, ?, ?, 45, ?, ?, ?, ?, ?, ?)""",
                (
                    "FREE OPEN SCHOLARSHIP TEST",
                    "Sunday Mega Scholarship & Talent Test 2027",
                    "Compete with top students in Foundation (Classes 6th–10th), Navodaya/Sainik Entrance & Competitive tracks. Win up to 100% Mock Test Scholarships and verified Certificates!",
                    default_dt,
                    "Online (Anti-Cheat Timed Portal Exam)",
                    json.dumps([
                        "Mathematics & Numerical Ability (15 Questions)",
                        "Mental Ability & Logical Reasoning (15 Questions)",
                        "General Science & GK / Current Affairs (10 Questions)",
                        "English / Hindi Comprehension (5 Questions)",
                    ]),
                    json.dumps([
                        "Rank 1–3: 100% FREE Paid Mock Test Series Unlock + Official Topper Poster",
                        "Rank 4–10: 50% Scholarship Coupon Code + Certificate of Excellence",
                        "75%+ Scorers: Verified Digital Certificate with Public Verification ID",
                        "All Participants: Detailed Weak-Topic Radar & 7-Day Focus Plan",
                    ]),
                    "Top scorers receive exclusive scholarship coupon codes directly from Admin.",
                    "Free entry for all students! Register via OTP on the Student Portal to participate.",
                    now,
                ),
            )

        # Seed Track Records (Editable by Admin)
        if conn.execute("SELECT COUNT(*) FROM track_records").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO track_records (badge, title_name, description, is_active) VALUES (?, ?, ?, 1)",
                [
                    (
                        "97.4% • Class 10 Foundation",
                        "Rohan Mehta",
                        "The weekly timed quizzes on the Student Mission 2.0 portal removed all my exam fear. My math accuracy improved dramatically.",
                    ),
                    (
                        "Selected • Sainik School",
                        "Ananya Gupta",
                        "Having batch-specific notes and unlimited mock test practice helped me revise weak topics again and again until I scored top marks.",
                    ),
                    (
                        "Parent Review",
                        "Mrs. Kavita Singh",
                        "Personal attention from one dedicated mentor and disciplined test schedules keep students consistent throughout the year.",
                    ),
                ],
            )

        conn.commit()
        _INITIALIZED_TARGETS.add(_current_target_key())
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
