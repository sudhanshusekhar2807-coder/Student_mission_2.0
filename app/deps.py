"""Shared FastAPI dependencies, authorization guards, file upload helpers, and scoring engine."""

from __future__ import annotations

import mimetypes
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import Cookie, Depends, HTTPException, Response, UploadFile, status

from app.auth import SESSION_COOKIE_NAME, fetch_user_from_cookie
from app.database import get_db, utc_now_iso
from app.storage import get_bytes, put_bytes

ALLOWED_MATERIAL_EXTS = {".pdf", ".txt", ".doc", ".docx", ".ppt", ".pptx", ".png", ".jpg", ".jpeg"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_PAYMENT_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_LINK_TABLES = {
    "notice_groups": "notice_id",
    "material_groups": "material_id",
    "assessment_groups": "assessment_id",
    "student_groups": "student_id",
}
MAX_UPLOAD_BYTES = int(
    os.environ.get(
        "SM_MAX_UPLOAD_BYTES",
        str(4 * 1024 * 1024 if os.environ.get("VERCEL") else 10 * 1024 * 1024),
    )
)


def _validate_file_signature(ext: str, data: bytes) -> None:
    """Verify leading magic bytes / basic content safety match the claimed extension."""
    if ext == ".png":
        ok = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif ext in (".jpg", ".jpeg"):
        ok = data.startswith(b"\xff\xd8\xff")
    elif ext == ".webp":
        ok = len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    elif ext == ".pdf":
        ok = data.startswith(b"%PDF-")
    elif ext in (".docx", ".pptx"):
        ok = data.startswith(b"PK\x03\x04")
    elif ext in (".doc", ".ppt"):
        ok = data.startswith(b"\xd0\xcf\x11\xe0")
    elif ext == ".svg":
        head = data[:2048].decode("utf-8", errors="ignore").lower()
        body_lower = data.decode("utf-8", errors="ignore").lower()
        ok = "<svg" in head and "<script" not in body_lower and "javascript:" not in body_lower
    elif ext == ".txt":
        ok = b"\x00" not in data[:1024]
    else:
        ok = True
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded file content does not match the '{ext}' file type or contains unsafe markup.",
        )


def validate_external_url(url: str) -> str:
    """Ensure external resource links use http or https schemes only."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="External resource URL must start with http:// or https://.",
        )
    return cleaned


def log_audit_event(
    conn: Any,
    actor_id: Optional[int],
    action: str,
    target_type: str,
    target_id: Any = "",
    details: str = "",
) -> None:
    """Record a privileged action in the audit_logs table."""
    conn.execute(
        """INSERT INTO audit_logs (actor_id, action, target_type, target_id, details, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (actor_id, action, target_type, str(target_id), (details or "")[:500], utc_now_iso()),
    )


def get_optional_user(
    sm_session: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    conn: Any = Depends(get_db),
) -> Optional[dict]:
    """Return authenticated user dict or None."""
    return fetch_user_from_cookie(conn, sm_session)


def get_current_user(user: Optional[dict] = Depends(get_optional_user)) -> dict:
    """Require any authenticated active user."""
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """Require authenticated admin role."""
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return user


def require_student(user: dict = Depends(get_current_user)) -> dict:
    """Require authenticated student role."""
    if user["role"] != "student":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Student access required.")
    return user


def get_student_group_ids(conn: Any, student_id: int) -> list[int]:
    """Return list of group IDs assigned to a student."""
    rows = conn.execute("SELECT group_id FROM student_groups WHERE student_id = ?", (student_id,)).fetchall()
    return [int(r["group_id"]) for r in rows]


def student_can_access(
    conn: Any,
    student_id: int,
    target_all: int,
    link_table: str,
    fk_column: str,
    item_id: int,
) -> bool:
    """Check whether a student can access an item targeted to all or specific groups."""
    if ALLOWED_LINK_TABLES.get(link_table) != fk_column:
        raise ValueError(f"Unsupported link table mapping: {link_table}.{fk_column}")
    if int(target_all) == 1:
        return True
    row = conn.execute(
        f"""
        SELECT 1 FROM {link_table} lg
        JOIN student_groups sg ON sg.group_id = lg.group_id
        WHERE lg.{fk_column} = ? AND sg.student_id = ?
        LIMIT 1
        """,
        (item_id, student_id),
    ).fetchone()
    return row is not None


async def save_upload_file(
    upload: UploadFile,
    subdir: str,
    allowed_exts: set[str],
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> tuple[str, str]:
    """Validate and persist an uploaded file safely, returning (relative_path, original_filename)."""
    original_name = Path(upload.filename or "file").name
    ext = Path(original_name).suffix.lower()
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(allowed_exts))}",
        )

    data = await upload.read()
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    if len(data) > max_bytes:
        limit_mb = max(1, round(max_bytes / (1024 * 1024), 1))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"File exceeds {limit_mb} MB size limit.")
    _validate_file_signature(ext, data)

    safe_name = f"{uuid.uuid4().hex}{ext}"
    relative_path = f"{subdir}/{safe_name}"
    mime = upload.content_type or mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    put_bytes(relative_path, data, content_type=mime)
    return relative_path, original_name


def serve_stored_file(relative_path: str, download_filename: Optional[str] = None) -> Response:
    """Serve a stored file from Supabase Storage or local disk."""
    data, media_type = get_bytes(relative_path)
    headers: dict[str, str] = {}
    if "svg" in (media_type or "").lower() or relative_path.lower().endswith(".svg"):
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    if download_filename:
        safe_fn = Path(download_filename).name.replace('"', "")
        headers["Content-Disposition"] = f'attachment; filename="{safe_fn}"'
    return Response(content=data, media_type=media_type, headers=headers)


def parse_iso_utc(ts: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def csv_safe_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection when exporting CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def finalize_attempt(
    conn: Any,
    attempt_id: int,
    answers_map: Optional[dict[int, Optional[str]]] = None,
    timed_out: bool = False,
) -> dict:
    """Grade and finalize an attempt, saving answers and computing score with negative marking."""
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not attempt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found.")
    if attempt["status"] != "in_progress":
        return dict(attempt)

    assessment = conn.execute("SELECT * FROM assessments WHERE id = ?", (attempt["assessment_id"],)).fetchone()
    questions = conn.execute(
        "SELECT * FROM questions WHERE assessment_id = ? ORDER BY sort_order ASC, id ASC",
        (attempt["assessment_id"],),
    ).fetchall()

    # Load existing saved answers if none explicitly passed (e.g. auto-expire)
    existing_rows = conn.execute(
        "SELECT question_id, selected_option FROM attempt_answers WHERE attempt_id = ?",
        (attempt_id,),
    ).fetchall()
    merged_answers: dict[int, Optional[str]] = {
        int(r["question_id"]): r["selected_option"] for r in existing_rows
    }
    if answers_map:
        for qid, opt in answers_map.items():
            merged_answers[int(qid)] = opt.upper() if opt else None

    neg = float(assessment["negative_marking"] or 0.0)
    score = 0.0
    total_marks = 0.0
    correct_count = 0
    wrong_count = 0
    unanswered_count = 0

    for q in questions:
        qid = int(q["id"])
        q_marks = float(q["marks"] or 1.0)
        total_marks += q_marks
        selected = merged_answers.get(qid)
        if selected not in ("A", "B", "C", "D"):
            selected = None

        if selected is None:
            unanswered_count += 1
            is_correct = 0
        elif selected == q["correct_option"]:
            correct_count += 1
            is_correct = 1
            score += q_marks
        else:
            wrong_count += 1
            is_correct = 0
            score -= neg

        conn.execute(
            """INSERT INTO attempt_answers (attempt_id, question_id, selected_option, is_correct)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(attempt_id, question_id)
               DO UPDATE SET selected_option = excluded.selected_option, is_correct = excluded.is_correct""",
            (attempt_id, qid, selected, is_correct),
        )

    score = round(max(0.0, score), 2)
    total_marks = round(total_marks, 2)
    final_status = "timed_out" if timed_out else "submitted"
    now_iso = utc_now_iso()

    conn.execute(
        """UPDATE attempts
           SET submitted_at = ?, score = ?, total_marks = ?,
               correct_count = ?, wrong_count = ?, unanswered_count = ?, status = ?
           WHERE id = ?""",
        (now_iso, score, total_marks, correct_count, wrong_count, unanswered_count, final_status, attempt_id),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone())
