"""Admin Panel endpoints: groups, students, targeted notices/materials, quizzes, paid mock tests, and payment approvals."""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator

from app.database import get_db, utc_now_iso
from app.deps import (
    ALLOWED_IMAGE_EXTS,
    ALLOWED_LINK_TABLES,
    ALLOWED_MATERIAL_EXTS,
    MAX_UPLOAD_BYTES,
    csv_safe_cell,
    log_audit_event,
    require_admin,
    save_upload_file,
    serve_stored_file,
    validate_external_url,
)
from app.ai_service import generate_flashcards_and_formulas, generate_mcqs, get_gemini_model, is_ai_configured
from app.email_service import (
    send_batch_alert_email,
    send_doubt_reply_email,
    send_fee_reminder_email,
    send_payment_status_email,
)
from app.storage import delete_bytes

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class GroupCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="", max_length=300)


class BatchCourseInput(BaseModel):
    title: str = Field(..., min_length=2, max_length=150)
    category: str = Field(..., min_length=2, max_length=60)
    target_audience: str = Field(..., min_length=2, max_length=120)
    duration: str = Field(..., min_length=2, max_length=100)
    mode: str = Field(..., min_length=2, max_length=60)
    timing: str = Field(..., min_length=2, max_length=120)
    highlights: list[str] = Field(default_factory=list)
    badge: str = Field(default="", max_length=50)
    is_active: bool = True
    create_student_group: bool = False


class StudentGroupsUpdate(BaseModel):
    group_ids: list[int]


class StudentStatusUpdate(BaseModel):
    is_active: bool


class NoticeCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=150)
    body: str = Field(..., min_length=2, max_length=3000)
    priority: str = Field(default="normal")
    target_all: bool = True
    group_ids: list[int] = Field(default_factory=list)
    notify_email: bool = False


class EnquiryUpdateInput(BaseModel):
    status: str = Field(..., pattern="^(new|contacted|demo_booked|enrolled|closed)$")
    admin_note: str = Field(default="", max_length=500)


class DoubtStatusInput(BaseModel):
    status: str = Field(..., pattern="^(open|resolved)$")


class PrivacyRequestReviewInput(BaseModel):
    status: str = Field(..., pattern="^(pending|in_review|completed|rejected)$")
    admin_note: str = Field(default="", max_length=800)


class CouponCreateInput(BaseModel):
    code: str = Field(..., min_length=3, max_length=32)
    discount_percent: int = Field(..., ge=1, le=100)
    max_uses: int = Field(default=0, ge=0, le=100000)
    expires_at: str = Field(default="", max_length=40)
    assessment_id: Optional[int] = None


class CouponToggleInput(BaseModel):
    is_active: bool


class ScholarshipCampaignInput(BaseModel):
    is_active: bool = True
    badge_text: str = Field(..., min_length=2, max_length=100)
    title: str = Field(..., min_length=3, max_length=180)
    subtitle: str = Field(..., min_length=5, max_length=600)
    exam_date_iso: str = Field(..., min_length=10, max_length=40)
    duration_minutes: int = Field(default=45, ge=5, le=240)
    mode: str = Field(default="Online", min_length=2, max_length=120)
    syllabus_items: list[str] = Field(default_factory=list)
    prizes: list[str] = Field(default_factory=list)
    reward_coupon_hint: str = Field(default="", max_length=300)
    registration_note: str = Field(default="", max_length=300)


class QotdCreateInput(BaseModel):
    q_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    question_text: str = Field(..., min_length=3, max_length=2000)
    option_a: str = Field(..., min_length=1, max_length=500)
    option_b: str = Field(..., min_length=1, max_length=500)
    option_c: str = Field(..., min_length=1, max_length=500)
    option_d: str = Field(..., min_length=1, max_length=500)
    correct_option: str = Field(..., pattern="^[AaBbCcDd]$")
    explanation: str = Field(default="", max_length=1000)
    topic: str = Field(default="", max_length=80)
    bonus_xp: int = Field(default=15, ge=5, le=100)


class QotdAiInput(BaseModel):
    q_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    topic: str = Field(..., min_length=3, max_length=200)
    exam_level: str = Field(default="Foundation (Classes 6th-10th)", max_length=120)
    bonus_xp: int = Field(default=15, ge=5, le=100)


class AdminFlashcardAiInput(BaseModel):
    chapter: str = Field(..., min_length=3, max_length=200)
    subject: str = Field(default="General", min_length=2, max_length=80)
    exam_level: str = Field(default="Foundation (Classes 6th-10th)", max_length=120)
    card_count: int = Field(default=8, ge=3, le=15)


class FeeCreateInput(BaseModel):
    student_id: Optional[int] = None
    group_id: Optional[int] = None
    month_label: str = Field(..., min_length=2, max_length=40)
    title: str = Field(default="Monthly Tuition Fee", min_length=2, max_length=120)
    amount_due: int = Field(..., gt=0, le=500000)
    amount_paid: int = Field(default=0, ge=0, le=500000)
    due_date: str = Field(default="", max_length=30)
    payment_mode: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=400)


class FeeUpdateInput(BaseModel):
    amount_paid: int = Field(..., ge=0, le=500000)
    payment_mode: str = Field(default="Cash", max_length=40)
    notes: str = Field(default="", max_length=400)


class QuestionInput(BaseModel):
    question_text: str = Field(..., min_length=2, max_length=2000)
    option_a: str = Field(..., min_length=1, max_length=500)
    option_b: str = Field(..., min_length=1, max_length=500)
    option_c: str = Field(..., min_length=1, max_length=500)
    option_d: str = Field(..., min_length=1, max_length=500)
    correct_option: str = Field(..., pattern="^[AaBbCcDd]$")
    marks: float = Field(default=1.0, gt=0)
    explanation: str = Field(default="", max_length=1000)
    topic: str = Field(default="", max_length=80)


class BulkQuestionsInput(BaseModel):
    questions: list[QuestionInput]


class AIQuestionGenerateInput(BaseModel):
    topic: str = Field(..., min_length=3, max_length=500)
    count: int = Field(default=5, ge=1, le=20)
    difficulty: str = Field(default="Medium", pattern="^(Easy|Medium|Hard|Mixed)$")
    exam_level: str = Field(default="Foundation (Classes 6th-10th)", min_length=2, max_length=120)
    marks: float = Field(default=2.0, gt=0, le=10.0)
    language: str = Field(default="English", pattern="^(English|Hindi|Bilingual \\(English \\+ Hindi\\))$")


class PaymentReviewInput(BaseModel):
    action: str = Field(..., pattern="^(approve|reject)$")
    admin_note: str = Field(default="", max_length=500)


class SiteSettingsUpdate(BaseModel):
    institute_name: str = Field(..., min_length=2, max_length=120)
    tagline: str = Field(..., min_length=2, max_length=250)
    announcement_text: str = Field(default="", max_length=300)
    phone: str = Field(..., min_length=6, max_length=40)
    whatsapp: str = Field(..., min_length=10, max_length=30)
    email: str = Field(..., min_length=5, max_length=120)
    address: str = Field(..., min_length=4, max_length=250)
    timings: str = Field(..., min_length=3, max_length=120)

    @field_validator("whatsapp")
    @classmethod
    def normalize_whatsapp(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value or "")
        if not (10 <= len(digits) <= 15):
            raise ValueError("WhatsApp number must contain 10 to 15 digits.")
        return digits


class MentorInput(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    role_badge: str = Field(..., min_length=2, max_length=120)
    qualification: str = Field(..., min_length=2, max_length=160)
    bio: str = Field(..., min_length=2, max_length=600)
    is_active: bool = True


class TrackRecordInput(BaseModel):
    badge: str = Field(..., min_length=2, max_length=100)
    title_name: str = Field(..., min_length=2, max_length=120)
    description: str = Field(..., min_length=2, max_length=600)
    is_active: bool = True


def _parse_group_ids(raw: str) -> list[int]:
    if not raw or not raw.strip():
        return []
    raw = raw.strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [int(x) for x in parsed]
    except Exception:
        pass
    return [int(part.strip()) for part in raw.split(",") if part.strip().isdigit()]


def _sync_target_groups(
    conn: sqlite3.Connection,
    link_table: str,
    fk_col: str,
    item_id: int,
    target_all: bool,
    group_ids: list[int],
) -> None:
    if ALLOWED_LINK_TABLES.get(link_table) != fk_col:
        raise ValueError(f"Unsupported link table mapping: {link_table}.{fk_col}")
    conn.execute(f"DELETE FROM {link_table} WHERE {fk_col} = ?", (item_id,))
    if target_all:
        return
    clean_ids = sorted(set(group_ids))
    if not clean_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select at least one group when not targeting All Students.",
        )
    placeholders = ",".join("?" for _ in clean_ids)
    valid_count = conn.execute(f"SELECT COUNT(*) FROM groups WHERE id IN ({placeholders})", clean_ids).fetchone()[0]
    if valid_count != len(clean_ids):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more selected groups do not exist.")
    for gid in clean_ids:
        conn.execute(f"INSERT INTO {link_table} ({fk_col}, group_id) VALUES (?, ?)", (item_id, gid))


def _fetch_group_map(conn: sqlite3.Connection, link_table: str, fk_col: str) -> dict[int, list[dict]]:
    if ALLOWED_LINK_TABLES.get(link_table) != fk_col:
        raise ValueError(f"Unsupported link table mapping: {link_table}.{fk_col}")
    rows = conn.execute(
        f"""SELECT lg.{fk_col} AS item_id, g.id, g.name
            FROM {link_table} lg
            JOIN groups g ON g.id = lg.group_id
            ORDER BY g.id ASC"""
    ).fetchall()
    mapping: dict[int, list[dict]] = {}
    for r in rows:
        mapping.setdefault(int(r["item_id"]), []).append({"id": int(r["id"]), "name": r["name"]})
    return mapping


def _get_target_student_emails(conn: sqlite3.Connection, target_all: bool, group_ids: list[int]) -> list[tuple[str, str]]:
    if target_all:
        rows = conn.execute(
            "SELECT email, name FROM users WHERE role = 'student' AND is_active = 1 ORDER BY id DESC"
        ).fetchall()
    else:
        clean_ids = sorted(set(group_ids))
        if not clean_ids:
            return []
        placeholders = ",".join("?" for _ in clean_ids)
        rows = conn.execute(
            f"""SELECT DISTINCT u.email, u.name
                FROM users u JOIN student_groups sg ON sg.student_id = u.id
                WHERE u.role = 'student' AND u.is_active = 1 AND sg.group_id IN ({placeholders})""",
            clean_ids,
        ).fetchall()
    return [(r["email"], r["name"]) for r in rows]


def _csv_response(filename: str, headers: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([csv_safe_cell(v) for v in row])
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/dashboard")
def admin_dashboard(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Return high-level metrics for Admin dashboard."""
    return {
        "students": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'student'").fetchone()[0],
        "groups": conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0],
        "batches": conn.execute("SELECT COUNT(*) FROM courses WHERE is_active = 1").fetchone()[0],
        "notices": conn.execute("SELECT COUNT(*) FROM notices").fetchone()[0],
        "materials": conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0],
        "quizzes": conn.execute("SELECT COUNT(*) FROM assessments WHERE type = 'quiz'").fetchone()[0],
        "mock_tests": conn.execute("SELECT COUNT(*) FROM assessments WHERE type = 'mock_test'").fetchone()[0],
        "pending_payments": conn.execute("SELECT COUNT(*) FROM mock_payments WHERE status = 'pending'").fetchone()[0],
        "enquiries": conn.execute("SELECT COUNT(*) FROM enquiries").fetchone()[0],
        "open_doubts": conn.execute("SELECT COUNT(*) FROM doubts WHERE status = 'open'").fetchone()[0],
        "pending_privacy_requests": conn.execute(
            "SELECT COUNT(*) FROM privacy_requests WHERE status IN ('pending', 'in_review')"
        ).fetchone()[0],
        "ai_enabled": is_ai_configured(),
        "ai_model": get_gemini_model(),
    }


def _serialize_batch(row: sqlite3.Row) -> dict:
    item = dict(row)
    try:
        item["highlights"] = json.loads(item["highlights"])
    except Exception:
        item["highlights"] = []
    return item


@router.get("/batches")
def list_batches(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all coaching batches (courses) with timings and visibility state."""
    rows = conn.execute("SELECT * FROM courses ORDER BY id ASC").fetchall()
    return {"batches": [_serialize_batch(r) for r in rows]}


@router.post("/batches", status_code=status.HTTP_201_CREATED)
def create_batch(payload: BatchCourseInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Create a new coaching batch with timing, mode, duration, and highlights."""
    clean_highlights = [h.strip() for h in payload.highlights if h.strip()]
    cur = conn.execute(
        """INSERT INTO courses
           (title, category, target_audience, duration, mode, timing, highlights, badge, is_active)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            payload.title.strip(),
            payload.category.strip(),
            payload.target_audience.strip(),
            payload.duration.strip(),
            payload.mode.strip(),
            payload.timing.strip(),
            json.dumps(clean_highlights),
            payload.badge.strip(),
            1 if payload.is_active else 0,
        ),
    )
    if payload.create_student_group:
        grp_name = payload.title.strip()
        if not conn.execute("SELECT id FROM groups WHERE LOWER(name) = LOWER(?)", (grp_name,)).fetchone():
            conn.execute(
                "INSERT INTO groups (name, description, created_at) VALUES (?, ?, ?)",
                (grp_name, f"{payload.target_audience.strip()} ({payload.timing.strip()})", utc_now_iso()),
            )
    conn.commit()
    row = conn.execute("SELECT * FROM courses WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"batch": _serialize_batch(row), "message": "New batch added!"}


@router.put("/batches/{batch_id}")
def update_batch(batch_id: int, payload: BatchCourseInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Edit an existing coaching batch, its timing, mode, duration, highlights, or active state."""
    if not conn.execute("SELECT id FROM courses WHERE id = ?", (batch_id,)).fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    clean_highlights = [h.strip() for h in payload.highlights if h.strip()]
    conn.execute(
        """UPDATE courses
           SET title = ?, category = ?, target_audience = ?, duration = ?, mode = ?,
               timing = ?, highlights = ?, badge = ?, is_active = ?
           WHERE id = ?""",
        (
            payload.title.strip(),
            payload.category.strip(),
            payload.target_audience.strip(),
            payload.duration.strip(),
            payload.mode.strip(),
            payload.timing.strip(),
            json.dumps(clean_highlights),
            payload.badge.strip(),
            1 if payload.is_active else 0,
            batch_id,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM courses WHERE id = ?", (batch_id,)).fetchone()
    return {"batch": _serialize_batch(row), "message": "Batch updated!"}


@router.delete("/batches/{batch_id}")
def delete_batch(batch_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Delete a coaching batch."""
    cur = conn.execute("DELETE FROM courses WHERE id = ?", (batch_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found.")
    return {"message": "Batch deleted."}


@router.get("/groups")
def list_groups(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all student groups with member counts."""
    rows = conn.execute(
        """SELECT g.id, g.name, g.description, g.created_at,
                  COUNT(sg.student_id) AS student_count
           FROM groups g
           LEFT JOIN student_groups sg ON sg.group_id = g.id
           GROUP BY g.id, g.name, g.description, g.created_at
           ORDER BY g.id ASC"""
    ).fetchall()
    return {"groups": [dict(r) for r in rows]}


@router.post("/groups", status_code=status.HTTP_201_CREATED)
def create_group(payload: GroupCreate, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Create a new student batch/group."""
    name = payload.name.strip()
    if conn.execute("SELECT id FROM groups WHERE LOWER(name) = LOWER(?)", (name,)).fetchone():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Group name already exists.")
    cur = conn.execute(
        "INSERT INTO groups (name, description, created_at) VALUES (?, ?, ?)",
        (name, payload.description.strip(), utc_now_iso()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"group": dict(row)}


@router.put("/groups/{group_id}")
def update_group(group_id: int, payload: GroupCreate, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Edit an existing student group's name and description."""
    if not conn.execute("SELECT id FROM groups WHERE id = ?", (group_id,)).fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found.")
    name = payload.name.strip()
    dup = conn.execute("SELECT id FROM groups WHERE LOWER(name) = LOWER(?) AND id != ?", (name, group_id)).fetchone()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Another group already uses that name.")
    conn.execute(
        "UPDATE groups SET name = ?, description = ? WHERE id = ?",
        (name, payload.description.strip(), group_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    return {"group": dict(row), "message": "Group updated!"}


@router.delete("/groups/{group_id}")
def delete_group(
    group_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Delete a group."""
    cur = conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found.")
    log_audit_event(conn, admin["id"], "delete_group", "group", group_id)
    conn.commit()
    return {"message": "Group deleted."}


@router.get("/students")
def list_students(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all registered students, assigned groups, and latest attempt summary for WhatsApp reports."""
    rows = conn.execute(
        "SELECT id, name, email, phone, is_active, created_at FROM users WHERE role = 'student' ORDER BY id DESC"
    ).fetchall()
    group_map = _fetch_group_map(conn, "student_groups", "student_id")
    att_rows = conn.execute(
        """SELECT atp.student_id, atp.score, atp.total_marks, atp.correct_count, atp.wrong_count,
                  atp.submitted_at, a.title AS assessment_title
           FROM attempts atp JOIN assessments a ON a.id = atp.assessment_id
           WHERE atp.status != 'in_progress'
           ORDER BY atp.submitted_at DESC, atp.id DESC"""
    ).fetchall()
    latest_by_stu: dict[int, dict] = {}
    for ar in att_rows:
        sid = int(ar["student_id"])
        if sid not in latest_by_stu:
            latest_by_stu[sid] = dict(ar)
    students = []
    for r in rows:
        item = dict(r)
        sid = int(r["id"])
        item["groups"] = group_map.get(sid, [])
        item["latest_attempt"] = latest_by_stu.get(sid)
        students.append(item)
    return {"students": students}


@router.put("/students/{student_id}/groups")
def assign_student_groups(
    student_id: int,
    payload: StudentGroupsUpdate,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Replace a student's assigned groups."""
    student = conn.execute("SELECT id FROM users WHERE id = ? AND role = 'student'", (student_id,)).fetchone()
    if not student:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    clean_ids = sorted(set(payload.group_ids))
    if clean_ids:
        placeholders = ",".join("?" for _ in clean_ids)
        count = conn.execute(f"SELECT COUNT(*) FROM groups WHERE id IN ({placeholders})", clean_ids).fetchone()[0]
        if count != len(clean_ids):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid group id provided.")
    conn.execute("DELETE FROM student_groups WHERE student_id = ?", (student_id,))
    for gid in clean_ids:
        conn.execute("INSERT INTO student_groups (student_id, group_id) VALUES (?, ?)", (student_id, gid))
    conn.commit()
    return {"message": "Student groups updated."}


@router.patch("/students/{student_id}/status")
def update_student_status(
    student_id: int,
    payload: StudentStatusUpdate,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Activate or deactivate a student account."""
    cur = conn.execute(
        "UPDATE users SET is_active = ? WHERE id = ? AND role = 'student'",
        (1 if payload.is_active else 0, student_id),
    )
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    log_audit_event(conn, admin["id"], "student_activate" if payload.is_active else "student_deactivate", "student", student_id)
    conn.commit()
    return {"message": "Student status updated."}


@router.get("/notices")
def list_notices(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all published notices with target group names."""
    rows = conn.execute("SELECT * FROM notices ORDER BY id DESC").fetchall()
    group_map = _fetch_group_map(conn, "notice_groups", "notice_id")
    notices = []
    for r in rows:
        item = dict(r)
        item["groups"] = group_map.get(int(r["id"]), [])
        notices.append(item)
    return {"notices": notices}


@router.post("/notices", status_code=status.HTTP_201_CREATED)
def create_notice(
    payload: NoticeCreate,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Publish a notice to All Students or specific groups."""
    priority = payload.priority if payload.priority in ("normal", "urgent") else "normal"
    cur = conn.execute(
        "INSERT INTO notices (title, body, priority, target_all, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (payload.title.strip(), payload.body.strip(), priority, 1 if payload.target_all else 0, admin["id"], utc_now_iso()),
    )
    notice_id = cur.lastrowid
    _sync_target_groups(conn, "notice_groups", "notice_id", notice_id, payload.target_all, payload.group_ids)
    conn.commit()
    emailed = 0
    if payload.notify_email:
        recipients = _get_target_student_emails(conn, payload.target_all, payload.group_ids)
        emailed = send_batch_alert_email(recipients, "Notice", payload.title.strip(), payload.body.strip())
    msg = f"Notice published. (Emailed {emailed} student(s).)" if emailed else "Notice published."
    return {"id": notice_id, "emailed_count": emailed, "message": msg}


@router.delete("/notices/{notice_id}")
def delete_notice(notice_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Delete a notice."""
    cur = conn.execute("DELETE FROM notices WHERE id = ?", (notice_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")
    return {"message": "Notice deleted."}


@router.get("/materials")
def list_materials(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all study materials with target group names."""
    rows = conn.execute("SELECT * FROM materials ORDER BY id DESC").fetchall()
    group_map = _fetch_group_map(conn, "material_groups", "material_id")
    materials = []
    for r in rows:
        item = dict(r)
        item["groups"] = group_map.get(int(r["id"]), [])
        materials.append(item)
    return {"materials": materials}


@router.post("/materials", status_code=status.HTTP_201_CREATED)
async def create_material(
    title: str = Form(...),
    subject: str = Form(...),
    description: str = Form(""),
    target_all: bool = Form(True),
    group_ids: str = Form(""),
    external_url: str = Form(""),
    notify_email: bool = Form(False),
    file: Optional[UploadFile] = File(default=None),
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Publish study material (file upload and/or link) to All Students or specific groups."""
    safe_external_url = validate_external_url(external_url)
    parsed_groups = _parse_group_ids(group_ids)
    if not target_all:
        clean_ids = sorted(set(parsed_groups))
        if not clean_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select at least one group when not targeting All Students.",
            )
        placeholders = ",".join("?" for _ in clean_ids)
        valid_count = conn.execute(f"SELECT COUNT(*) FROM groups WHERE id IN ({placeholders})", clean_ids).fetchone()[0]
        if valid_count != len(clean_ids):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more selected groups do not exist.")

    file_path = ""
    original_filename = ""
    if file and file.filename:
        file_path, original_filename = await save_upload_file(file, "materials", ALLOWED_MATERIAL_EXTS)
    elif not safe_external_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either a study material file or an external resource URL.",
        )

    cur = conn.execute(
        """INSERT INTO materials
           (title, subject, description, file_path, original_filename, external_url, target_all, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            title.strip(),
            subject.strip(),
            description.strip(),
            file_path,
            original_filename,
            safe_external_url,
            1 if target_all else 0,
            admin["id"],
            utc_now_iso(),
        ),
    )
    material_id = cur.lastrowid
    _sync_target_groups(conn, "material_groups", "material_id", material_id, target_all, parsed_groups)
    conn.commit()
    emailed = 0
    if notify_email:
        recipients = _get_target_student_emails(conn, target_all, parsed_groups)
        emailed = send_batch_alert_email(
            recipients,
            "Study Material",
            title.strip(),
            f"Subject: {subject.strip()}. {description.strip()}",
        )
    msg = f"Study material published. (Emailed {emailed} student(s).)" if emailed else "Study material published."
    return {"id": material_id, "emailed_count": emailed, "message": msg}


@router.get("/materials/{material_id}/file")
def download_material_admin(material_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Download study material file as Admin."""
    row = conn.execute("SELECT file_path, original_filename FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not row or not row["file_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Material file not found.")
    return serve_stored_file(row["file_path"], download_filename=row["original_filename"] or "material")


@router.delete("/materials/{material_id}")
def delete_material(
    material_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Delete a study material and clean up its stored file."""
    row = conn.execute("SELECT file_path, title FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Material not found.")
    conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))
    log_audit_event(conn, admin["id"], "delete_material", "material", material_id, row["title"])
    conn.commit()
    if row["file_path"]:
        delete_bytes(row["file_path"])
    return {"message": "Material deleted."}


def _insert_questions(conn: sqlite3.Connection, assessment_id: int, questions: list[QuestionInput]) -> int:
    max_order_row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM questions WHERE assessment_id = ?", (assessment_id,)
    ).fetchone()
    next_order = int(max_order_row[0]) + 1
    for q in questions:
        conn.execute(
            """INSERT INTO questions
               (assessment_id, question_text, option_a, option_b, option_c, option_d, correct_option, marks, explanation, topic, sort_order)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                assessment_id,
                q.question_text.strip(),
                q.option_a.strip(),
                q.option_b.strip(),
                q.option_c.strip(),
                q.option_d.strip(),
                q.correct_option.upper(),
                float(q.marks),
                q.explanation.strip(),
                q.topic.strip()[:80],
                next_order,
            ),
        )
        next_order += 1
    return len(questions)


@router.get("/assessments")
def list_assessments(type: Optional[str] = None, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List all quizzes and paid mock tests with counts and target groups."""
    where = ""
    params: tuple = ()
    if type in ("quiz", "mock_test"):
        where = "WHERE a.type = ?"
        params = (type,)

    rows = conn.execute(
        f"""SELECT a.*,
                   (SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id) AS question_count,
                   (SELECT COUNT(*) FROM attempts atp WHERE atp.assessment_id = a.id AND atp.status != 'in_progress') AS attempt_count,
                   (SELECT COUNT(*) FROM mock_payments mp WHERE mp.assessment_id = a.id AND mp.status = 'pending') AS pending_payments
            FROM assessments a
            {where}
            ORDER BY a.id DESC""",
        params,
    ).fetchall()
    group_map = _fetch_group_map(conn, "assessment_groups", "assessment_id")
    items = []
    for r in rows:
        item = dict(r)
        item["groups"] = group_map.get(int(r["id"]), [])
        item["has_qr"] = bool(r["qr_image_path"])
        items.append(item)
    return {"assessments": items}


@router.get("/assessments/{assessment_id}")
def get_assessment_detail(assessment_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Return full assessment metadata and questions for editing."""
    row = conn.execute("SELECT * FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    questions = [
        dict(q)
        for q in conn.execute(
            "SELECT * FROM questions WHERE assessment_id = ? ORDER BY sort_order ASC, id ASC", (assessment_id,)
        ).fetchall()
    ]
    groups = [
        dict(g)
        for g in conn.execute(
            """SELECT g.id, g.name FROM assessment_groups ag
               JOIN groups g ON g.id = ag.group_id
               WHERE ag.assessment_id = ?""",
            (assessment_id,),
        ).fetchall()
    ]
    item = dict(row)
    item["has_qr"] = bool(row["qr_image_path"])
    item["groups"] = groups
    item["questions"] = questions
    return {"assessment": item}


@router.post("/assessments", status_code=status.HTTP_201_CREATED)
async def create_assessment(
    title: str = Form(...),
    description: str = Form(""),
    type: str = Form(...),
    time_limit_minutes: int = Form(...),
    negative_marking: float = Form(0.0),
    allow_retakes: bool = Form(True),
    price_inr: int = Form(0),
    upi_id: str = Form(""),
    target_all: bool = Form(True),
    group_ids: str = Form(""),
    is_published: bool = Form(True),
    notify_email: bool = Form(False),
    shuffle_questions: bool = Form(False),
    anti_cheat_enabled: bool = Form(False),
    max_tab_switches: int = Form(3),
    questions_json: str = Form(""),
    qr_image: Optional[UploadFile] = File(default=None),
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Create a timed quiz or a paid mock test (with specific QR code upload)."""
    if type not in ("quiz", "mock_test"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Type must be 'quiz' or 'mock_test'.")
    if time_limit_minutes <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Time limit must be > 0 minutes.")
    if negative_marking < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Negative marking cannot be negative.")

    if type == "quiz":
        effective_price = 0
        effective_retakes = 1 if allow_retakes else 0
    else:
        if price_inr <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Paid mock test must have a fee greater than ₹0.",
            )
        effective_price = int(price_inr)
        # Approved mock test unlocks unlimited attempts for that student
        effective_retakes = 1

    parsed_groups = _parse_group_ids(group_ids)
    if not target_all:
        clean_ids = sorted(set(parsed_groups))
        if not clean_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select at least one group when not targeting All Students.",
            )
        placeholders = ",".join("?" for _ in clean_ids)
        valid_count = conn.execute(f"SELECT COUNT(*) FROM groups WHERE id IN ({placeholders})", clean_ids).fetchone()[0]
        if valid_count != len(clean_ids):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more selected groups do not exist.")

    q_models: list[QuestionInput] = []
    if questions_json.strip():
        try:
            raw_list = json.loads(questions_json)
            q_models = [QuestionInput(**item) for item in raw_list]
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid questions JSON: {exc}")

    qr_path = ""
    if qr_image and qr_image.filename:
        qr_path, _ = await save_upload_file(qr_image, "qrs", ALLOWED_IMAGE_EXTS)
    elif type == "mock_test" and not upi_id.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload a Payment QR image (or specify a UPI ID) for a paid mock test.",
        )

    safe_max_switches = max(0, min(int(max_tab_switches), 20))
    cur = conn.execute(
        """INSERT INTO assessments
           (title, description, type, time_limit_minutes, negative_marking, allow_retakes,
            price_inr, qr_image_path, upi_id, target_all, is_published,
            shuffle_questions, anti_cheat_enabled, max_tab_switches, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            title.strip(),
            description.strip(),
            type,
            int(time_limit_minutes),
            float(negative_marking),
            effective_retakes,
            effective_price,
            qr_path,
            upi_id.strip(),
            1 if target_all else 0,
            1 if is_published else 0,
            1 if shuffle_questions else 0,
            1 if anti_cheat_enabled else 0,
            safe_max_switches,
            admin["id"],
            utc_now_iso(),
        ),
    )
    assessment_id = cur.lastrowid
    _sync_target_groups(conn, "assessment_groups", "assessment_id", assessment_id, target_all, parsed_groups)

    added_questions = 0
    if q_models:
        added_questions = _insert_questions(conn, assessment_id, q_models)

    conn.commit()
    emailed = 0
    if notify_email and is_published:
        recipients = _get_target_student_emails(conn, target_all, parsed_groups)
        kind = "Timed Quiz" if type == "quiz" else "Paid Mock Test"
        emailed = send_batch_alert_email(
            recipients,
            kind,
            title.strip(),
            f"{time_limit_minutes} min &bull; {description.strip()}".replace("&bull;", "|"),
        )
    base_msg = f"{'Timed quiz' if type == 'quiz' else 'Paid mock test'} created."
    return {
        "id": assessment_id,
        "added_questions": added_questions,
        "emailed_count": emailed,
        "message": f"{base_msg} (Emailed {emailed} student(s).)" if emailed else base_msg,
    }


@router.patch("/assessments/{assessment_id}")
async def update_assessment(
    assessment_id: int,
    is_published: Optional[bool] = Form(default=None),
    time_limit_minutes: Optional[int] = Form(default=None),
    price_inr: Optional[int] = Form(default=None),
    upi_id: Optional[str] = Form(default=None),
    shuffle_questions: Optional[bool] = Form(default=None),
    anti_cheat_enabled: Optional[bool] = Form(default=None),
    max_tab_switches: Optional[int] = Form(default=None),
    qr_image: Optional[UploadFile] = File(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update assessment publish state, time limit, price, or QR image."""
    row = conn.execute("SELECT * FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")

    updates = []
    params: list = []
    if is_published is not None:
        updates.append("is_published = ?")
        params.append(1 if is_published else 0)
    if time_limit_minutes is not None:
        if time_limit_minutes <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Time limit must be > 0.")
        updates.append("time_limit_minutes = ?")
        params.append(int(time_limit_minutes))
    if price_inr is not None and row["type"] == "mock_test":
        if price_inr <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Price must be > 0.")
        updates.append("price_inr = ?")
        params.append(int(price_inr))
    if upi_id is not None:
        updates.append("upi_id = ?")
        params.append(upi_id.strip())
    if shuffle_questions is not None:
        updates.append("shuffle_questions = ?")
        params.append(1 if shuffle_questions else 0)
    if anti_cheat_enabled is not None:
        updates.append("anti_cheat_enabled = ?")
        params.append(1 if anti_cheat_enabled else 0)
    if max_tab_switches is not None:
        updates.append("max_tab_switches = ?")
        params.append(max(0, min(int(max_tab_switches), 20)))
    if qr_image and qr_image.filename:
        qr_path, _ = await save_upload_file(qr_image, "qrs", ALLOWED_IMAGE_EXTS)
        updates.append("qr_image_path = ?")
        params.append(qr_path)

    if updates:
        params.append(assessment_id)
        conn.execute(f"UPDATE assessments SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()
    return {"message": "Assessment updated."}


@router.delete("/assessments/{assessment_id}")
def delete_assessment(
    assessment_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Delete an assessment, its questions/attempts, and clean up its QR file."""
    row = conn.execute("SELECT qr_image_path, title FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    conn.execute("DELETE FROM assessments WHERE id = ?", (assessment_id,))
    log_audit_event(conn, admin["id"], "delete_assessment", "assessment", assessment_id, row["title"])
    conn.commit()
    if row["qr_image_path"]:
        delete_bytes(row["qr_image_path"])
    return {"message": "Assessment deleted."}


@router.post("/assessments/{assessment_id}/questions", status_code=status.HTTP_201_CREATED)
def add_questions(
    assessment_id: int,
    payload: BulkQuestionsInput,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Add one or more questions to an assessment."""
    if not conn.execute("SELECT id FROM assessments WHERE id = ?", (assessment_id,)).fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    if not payload.questions:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide at least one question.")
    count = _insert_questions(conn, assessment_id, payload.questions)
    conn.commit()
    return {"added": count, "message": f"Added {count} question(s)."}


@router.post("/assessments/{assessment_id}/questions/ai-generate")
def ai_generate_questions_preview(
    assessment_id: int,
    payload: AIQuestionGenerateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Generate MCQ questions via Gemini AI for admin review before saving."""
    if not conn.execute("SELECT id FROM assessments WHERE id = ?", (assessment_id,)).fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    questions = generate_mcqs(
        topic=payload.topic,
        count=payload.count,
        difficulty=payload.difficulty,
        exam_level=payload.exam_level,
        marks=payload.marks,
        language=payload.language,
    )
    log_audit_event(
        conn,
        admin["id"],
        "ai_generate_questions",
        "assessment",
        assessment_id,
        f"count={len(questions)} diff={payload.difficulty} topic={payload.topic[:80]}",
    )
    conn.commit()
    return {
        "questions": questions,
        "count": len(questions),
        "model": get_gemini_model(),
        "message": f"Generated {len(questions)} question(s). Review and click Save Selected to add them.",
    }


@router.post("/assessments/{assessment_id}/questions/csv", status_code=status.HTTP_201_CREATED)
async def import_questions_csv(
    assessment_id: int,
    file: UploadFile = File(...),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Bulk import MCQ questions from CSV (question,option_a,option_b,option_c,option_d,correct_option,marks,explanation)."""
    if not conn.execute("SELECT id FROM assessments WHERE id = ?", (assessment_id,)).fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        limit_mb = max(1, round(MAX_UPLOAD_BYTES / (1024 * 1024), 1))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"CSV exceeds {limit_mb} MB size limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV must be UTF-8 encoded.")

    reader = csv.DictReader(io.StringIO(text))
    required_cols = {"question", "option_a", "option_b", "option_c", "option_d", "correct_option"}
    headers = {h.strip() for h in (reader.fieldnames or []) if h}
    missing = sorted(required_cols - headers)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV missing required column(s): {', '.join(missing)}",
        )

    parsed: list[QuestionInput] = []
    for row_num, row in enumerate(reader, start=2):
        if not (row.get("question") or "").strip():
            continue
        try:
            parsed.append(
                QuestionInput(
                    question_text=(row.get("question") or "").strip(),
                    option_a=(row.get("option_a") or "").strip(),
                    option_b=(row.get("option_b") or "").strip(),
                    option_c=(row.get("option_c") or "").strip(),
                    option_d=(row.get("option_d") or "").strip(),
                    correct_option=(row.get("correct_option") or "").strip(),
                    marks=float((row.get("marks") or "").strip() or 1.0),
                    explanation=(row.get("explanation") or "").strip(),
                    topic=(row.get("topic") or "").strip(),
                )
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid CSV data on row {row_num}: {exc}",
            )
    if not parsed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid questions found in CSV.")
    count = _insert_questions(conn, assessment_id, parsed)
    conn.commit()
    return {"added": count, "message": f"Imported {count} question(s) from CSV."}


@router.delete("/questions/{question_id}")
def delete_question(question_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Delete a single question."""
    cur = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found.")
    return {"message": "Question deleted."}


@router.get("/assessments/{assessment_id}/qr")
def preview_assessment_qr(assessment_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Serve mock test QR image to Admin."""
    row = conn.execute("SELECT qr_image_path FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row or not row["qr_image_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QR image not found.")
    return serve_stored_file(row["qr_image_path"])


@router.get("/assessments/{assessment_id}/results")
def assessment_results(assessment_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """View student attempt leaderboard with phone, rank, percentile, accuracy, and tab-switch flags."""
    a_row = conn.execute("SELECT title FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    rows = conn.execute(
        """SELECT atp.*, u.name AS student_name, u.email AS student_email, u.phone AS student_phone
           FROM attempts atp
           JOIN users u ON u.id = atp.student_id
           WHERE atp.assessment_id = ? AND atp.status != 'in_progress'
           ORDER BY atp.score DESC, atp.submitted_at ASC""",
        (assessment_id,),
    ).fetchall()
    total = len(rows)
    out = []
    for idx, r in enumerate(rows, start=1):
        d = dict(r)
        attempted_q = int(d.get("correct_count") or 0) + int(d.get("wrong_count") or 0)
        d["rank"] = idx
        d["total_participants"] = total
        d["percentile"] = 100.0 if total <= 1 else round(((total - idx) / (total - 1)) * 100, 1)
        d["accuracy_pct"] = round((int(d.get("correct_count") or 0) / attempted_q) * 100, 1) if attempted_q > 0 else 0.0
        d["assessment_title"] = a_row["title"] if a_row else ""
        out.append(d)
    return {"results": out, "assessment_title": a_row["title"] if a_row else ""}


@router.get("/payments")
def list_payments(status_filter: Optional[str] = None, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List paid mock test unlock requests for Admin approval."""
    where = ""
    params: tuple = ()
    if status_filter in ("pending", "approved", "rejected"):
        where = "WHERE mp.status = ?"
        params = (status_filter,)

    rows = conn.execute(
        f"""SELECT mp.*, u.name AS student_name, u.email AS student_email, u.phone AS student_phone,
                   a.title AS mock_title
            FROM mock_payments mp
            JOIN users u ON u.id = mp.student_id
            JOIN assessments a ON a.id = mp.assessment_id
            {where}
            ORDER BY CASE mp.status WHEN 'pending' THEN 0 WHEN 'rejected' THEN 1 ELSE 2 END, mp.id DESC""",
        params,
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["has_screenshot"] = bool(r["screenshot_path"])
        items.append(d)
    return {"payments": items}


@router.get("/payments/{payment_id}/screenshot")
def view_payment_screenshot(payment_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Serve uploaded payment proof screenshot to Admin."""
    row = conn.execute("SELECT screenshot_path FROM mock_payments WHERE id = ?", (payment_id,)).fetchone()
    if not row or not row["screenshot_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment screenshot not found.")
    return serve_stored_file(row["screenshot_path"])


@router.post("/payments/{payment_id}/review")
def review_payment(
    payment_id: int,
    payload: PaymentReviewInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Approve or reject a student's QR payment for a paid mock test."""
    row = conn.execute("SELECT * FROM mock_payments WHERE id = ?", (payment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment request not found.")
    new_status = "approved" if payload.action == "approve" else "rejected"
    conn.execute(
        """UPDATE mock_payments
           SET status = ?, admin_note = ?, reviewed_by = ?, reviewed_at = ?
           WHERE id = ?""",
        (new_status, payload.admin_note.strip(), admin["id"], utc_now_iso(), payment_id),
    )
    log_audit_event(
        conn,
        admin["id"],
        f"payment_{new_status}",
        "mock_payment",
        payment_id,
        f"student_id={row['student_id']} assessment_id={row['assessment_id']} utr={row['utr_number']}",
    )
    conn.commit()
    try:
        info = conn.execute(
            """SELECT u.email, u.name, a.title AS mock_title
               FROM users u JOIN assessments a ON a.id = ?
               WHERE u.id = ?""",
            (row["assessment_id"], row["student_id"]),
        ).fetchone()
        if info:
            send_payment_status_email(
                info["email"], info["name"], info["mock_title"], new_status, payload.admin_note.strip()
            )
    except Exception:
        pass
    return {
        "status": new_status,
        "message": (
            "Payment approved! Student now has unlimited access to this mock test."
            if new_status == "approved"
            else "Payment rejected."
        ),
    }


@router.get("/enquiries")
def list_enquiries(status_filter: Optional[str] = None, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List public admission/demo enquiries with optional pipeline status filter."""
    if status_filter in ("new", "contacted", "demo_booked", "enrolled", "closed"):
        rows = conn.execute("SELECT * FROM enquiries WHERE status = ? ORDER BY id DESC", (status_filter,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM enquiries ORDER BY id DESC").fetchall()
    return {"enquiries": [dict(r) for r in rows]}


@router.patch("/enquiries/{enquiry_id}")
def update_enquiry(
    enquiry_id: int,
    payload: EnquiryUpdateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update enquiry pipeline status and follow-up note."""
    cur = conn.execute(
        "UPDATE enquiries SET status = ?, admin_note = ?, updated_at = ? WHERE id = ?",
        (payload.status, payload.admin_note.strip(), utc_now_iso(), enquiry_id),
    )
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enquiry not found.")
    log_audit_event(conn, admin["id"], f"enquiry_{payload.status}", "enquiry", enquiry_id, payload.admin_note.strip()[:120])
    conn.commit()
    return {"message": "Enquiry updated."}


@router.delete("/enquiries/{enquiry_id}")
def delete_enquiry(
    enquiry_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Delete an enquiry entry."""
    cur = conn.execute("DELETE FROM enquiries WHERE id = ?", (enquiry_id,))
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enquiry not found.")
    log_audit_event(conn, admin["id"], "delete_enquiry", "enquiry", enquiry_id)
    conn.commit()
    return {"message": "Enquiry deleted."}


@router.get("/export/students.csv")
def export_students_csv(conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Export registered students and assigned batch groups as formula-safe CSV."""
    rows = conn.execute(
        "SELECT id, name, email, phone, is_active, consent_accepted, consent_version, created_at FROM users WHERE role = 'student' ORDER BY id DESC"
    ).fetchall()
    group_map = _fetch_group_map(conn, "student_groups", "student_id")
    csv_rows = [
        [
            r["id"],
            r["name"],
            r["email"],
            r["phone"],
            "Active" if r["is_active"] else "Inactive",
            "; ".join(g["name"] for g in group_map.get(int(r["id"]), [])),
            "Yes" if r["consent_accepted"] else "No",
            r["consent_version"],
            r["created_at"],
        ]
        for r in rows
    ]
    return _csv_response(
        "students.csv",
        ["ID", "Name", "Email", "Phone", "Status", "Groups", "DPDP Consent", "Policy Version", "Joined At"],
        csv_rows,
    )


@router.get("/export/enquiries.csv")
def export_enquiries_csv(conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Export demo & admission enquiries as formula-safe CSV."""
    rows = conn.execute("SELECT * FROM enquiries ORDER BY id DESC").fetchall()
    csv_rows = [
        [
            r["id"],
            r["name"],
            r["phone"],
            r["target_program"],
            r["mode"],
            r["status"],
            r["admin_note"],
            r["message"],
            r["created_at"],
        ]
        for r in rows
    ]
    return _csv_response(
        "enquiries.csv",
        ["ID", "Name", "Phone", "Target Program", "Mode", "Status", "Admin Note", "Message", "Created At"],
        csv_rows,
    )


@router.get("/export/payments.csv")
def export_payments_csv(conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Export mock test payment records as formula-safe CSV."""
    rows = conn.execute(
        """SELECT mp.id, u.name AS student_name, u.email AS student_email, u.phone AS student_phone,
                  a.title AS mock_title, mp.amount_inr, mp.utr_number, mp.status,
                  mp.admin_note, mp.reviewed_at, mp.created_at
           FROM mock_payments mp
           JOIN users u ON u.id = mp.student_id
           JOIN assessments a ON a.id = mp.assessment_id
           ORDER BY mp.id DESC"""
    ).fetchall()
    csv_rows = [
        [
            r["id"],
            r["student_name"],
            r["student_email"],
            r["student_phone"],
            r["mock_title"],
            r["amount_inr"],
            r["utr_number"],
            r["status"],
            r["admin_note"],
            r["reviewed_at"],
            r["created_at"],
        ]
        for r in rows
    ]
    return _csv_response(
        "payments.csv",
        ["ID", "Student", "Email", "Phone", "Mock Test", "Amount (INR)", "UTR", "Status", "Admin Note", "Reviewed At", "Submitted At"],
        csv_rows,
    )


@router.get("/export/assessments/{assessment_id}/results.csv")
def export_assessment_results_csv(assessment_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Export assessment attempt results as formula-safe CSV."""
    a_row = conn.execute("SELECT title FROM assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not a_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    rows = conn.execute(
        """SELECT atp.*, u.name AS student_name, u.email AS student_email
           FROM attempts atp JOIN users u ON u.id = atp.student_id
           WHERE atp.assessment_id = ? AND atp.status != 'in_progress'
           ORDER BY atp.score DESC, atp.submitted_at ASC""",
        (assessment_id,),
    ).fetchall()
    csv_rows = [
        [
            idx,
            r["student_name"],
            r["student_email"],
            r["score"],
            r["total_marks"],
            r["correct_count"],
            r["wrong_count"],
            r["unanswered_count"],
            r["status"],
            r["submitted_at"],
        ]
        for idx, r in enumerate(rows, start=1)
    ]
    return _csv_response(
        f"assessment-{assessment_id}-results.csv",
        ["Rank", "Student", "Email", "Score", "Total Marks", "Correct", "Wrong", "Unanswered", "Status", "Submitted At"],
        csv_rows,
    )


def _serialize_admin_doubts(conn: sqlite3.Connection, doubt_rows: list) -> list[dict]:
    if not doubt_rows:
        return []
    d_ids = [int(r["id"]) for r in doubt_rows]
    placeholders = ",".join("?" for _ in d_ids)
    reply_rows = conn.execute(
        f"""SELECT dr.*, COALESCE(u.name, CASE WHEN dr.author_role = 'admin' THEN 'Faculty' ELSE 'Student' END) AS author_name
            FROM doubt_replies dr
            LEFT JOIN users u ON u.id = dr.author_id
            WHERE dr.doubt_id IN ({placeholders})
            ORDER BY dr.id ASC""",
        d_ids,
    ).fetchall()
    replies_by_doubt: dict[int, list[dict]] = {}
    for rr in reply_rows:
        rd = dict(rr)
        rd["has_image"] = bool(rd.pop("image_path", ""))
        replies_by_doubt.setdefault(int(rd["doubt_id"]), []).append(rd)
    out = []
    for dr in doubt_rows:
        item = dict(dr)
        item["has_image"] = bool(item.pop("image_path", ""))
        item["replies"] = replies_by_doubt.get(int(item["id"]), [])
        item["reply_count"] = len(item["replies"])
        out.append(item)
    return out


@router.get("/doubts")
def list_admin_doubts(status_filter: Optional[str] = None, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List student doubts for faculty resolution."""
    if status_filter in ("open", "resolved"):
        rows = conn.execute(
            """SELECT d.*, u.name AS student_name, u.email AS student_email, g.name AS group_name
               FROM doubts d
               JOIN users u ON u.id = d.student_id
               LEFT JOIN groups g ON g.id = d.group_id
               WHERE d.status = ?
               ORDER BY d.updated_at DESC, d.id DESC LIMIT 200""",
            (status_filter,),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT d.*, u.name AS student_name, u.email AS student_email, g.name AS group_name
               FROM doubts d
               JOIN users u ON u.id = d.student_id
               LEFT JOIN groups g ON g.id = d.group_id
               ORDER BY CASE d.status WHEN 'open' THEN 0 ELSE 1 END, d.updated_at DESC, d.id DESC LIMIT 200"""
        ).fetchall()
    return {"doubts": _serialize_admin_doubts(conn, rows)}


@router.post("/doubts/{doubt_id}/reply", status_code=status.HTTP_201_CREATED)
async def admin_reply_doubt(
    doubt_id: int,
    body: str = Form(...),
    mark_resolved: bool = Form(False),
    image: Optional[UploadFile] = File(default=None),
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Post a faculty reply to a student doubt and optionally mark it resolved."""
    row = conn.execute(
        """SELECT d.*, u.email AS student_email, u.name AS student_name
           FROM doubts d JOIN users u ON u.id = d.student_id WHERE d.id = ?""",
        (doubt_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    clean_body = body.strip()
    if len(clean_body) < 2 or len(clean_body) > 3000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Reply must be 2 to 3000 characters.")

    img_path = ""
    if image and image.filename:
        img_path, _ = await save_upload_file(image, "doubts", ALLOWED_IMAGE_EXTS)

    now = utc_now_iso()
    cur = conn.execute(
        """INSERT INTO doubt_replies (doubt_id, author_id, author_role, body, image_path, created_at)
           VALUES (?, ?, 'admin', ?, ?, ?)""",
        (doubt_id, admin["id"], clean_body, img_path, now),
    )
    new_status = "resolved" if mark_resolved else row["status"]
    conn.execute("UPDATE doubts SET status = ?, updated_at = ? WHERE id = ?", (new_status, now, doubt_id))
    log_audit_event(conn, admin["id"], "doubt_reply", "doubt", doubt_id, f"resolved={mark_resolved}")
    conn.commit()
    try:
        send_doubt_reply_email(row["student_email"], row["student_name"], row["title"], clean_body)
    except Exception:
        pass
    return {"id": cur.lastrowid, "status": new_status, "message": "Reply posted!"}


@router.patch("/doubts/{doubt_id}/status")
def admin_update_doubt_status(
    doubt_id: int,
    payload: DoubtStatusInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    cur = conn.execute(
        "UPDATE doubts SET status = ?, updated_at = ? WHERE id = ?",
        (payload.status, utc_now_iso(), doubt_id),
    )
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    log_audit_event(conn, admin["id"], f"doubt_{payload.status}", "doubt", doubt_id)
    conn.commit()
    return {"message": f"Doubt marked {payload.status}."}


@router.delete("/doubts/{doubt_id}")
def admin_delete_doubt(
    doubt_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    d_row = conn.execute("SELECT image_path, title FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not d_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    r_rows = conn.execute("SELECT image_path FROM doubt_replies WHERE doubt_id = ?", (doubt_id,)).fetchall()
    conn.execute("DELETE FROM doubts WHERE id = ?", (doubt_id,))
    log_audit_event(conn, admin["id"], "delete_doubt", "doubt", doubt_id, d_row["title"])
    conn.commit()
    if d_row["image_path"]:
        delete_bytes(d_row["image_path"])
    for rr in r_rows:
        if rr["image_path"]:
            delete_bytes(rr["image_path"])
    return {"message": "Doubt deleted."}


@router.get("/doubts/{doubt_id}/image")
def get_admin_doubt_image(doubt_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    row = conn.execute("SELECT image_path FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not row or not row["image_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
    return serve_stored_file(row["image_path"])


@router.get("/doubt-replies/{reply_id}/image")
def get_admin_reply_image(reply_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Response:
    row = conn.execute("SELECT image_path FROM doubt_replies WHERE id = ?", (reply_id,)).fetchone()
    if not row or not row["image_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
    return serve_stored_file(row["image_path"])


@router.get("/privacy-requests")
def list_privacy_requests(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List student DPDP privacy/deletion/grievance requests."""
    rows = conn.execute(
        """SELECT pr.*, u.name AS student_name, u.email AS student_email, u.phone AS student_phone
           FROM privacy_requests pr JOIN users u ON u.id = pr.student_id
           ORDER BY CASE pr.status WHEN 'pending' THEN 0 WHEN 'in_review' THEN 1 ELSE 2 END, pr.id DESC"""
    ).fetchall()
    return {"requests": [dict(r) for r in rows]}


@router.patch("/privacy-requests/{request_id}")
def review_privacy_request(
    request_id: int,
    payload: PrivacyRequestReviewInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update status and admin note on a student DPDP request."""
    now = utc_now_iso()
    resolved_at = now if payload.status in ("completed", "rejected") else ""
    cur = conn.execute(
        """UPDATE privacy_requests
           SET status = ?, admin_note = ?, resolved_by = ?, resolved_at = ?
           WHERE id = ?""",
        (payload.status, payload.admin_note.strip(), admin["id"], resolved_at, request_id),
    )
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Privacy request not found.")
    log_audit_event(
        conn, admin["id"], f"dpdp_request_{payload.status}", "privacy_request", request_id, payload.admin_note.strip()[:120]
    )
    conn.commit()
    return {"message": "Privacy request updated."}


@router.get("/coupons")
def list_coupons(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List scholarship/discount coupon codes for paid mock tests."""
    rows = conn.execute(
        """SELECT c.*, a.title AS assessment_title
           FROM coupons c LEFT JOIN assessments a ON a.id = c.assessment_id
           ORDER BY c.id DESC"""
    ).fetchall()
    return {"coupons": [dict(r) for r in rows]}


@router.post("/coupons", status_code=status.HTTP_201_CREATED)
def create_coupon(
    payload: CouponCreateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Create a scholarship/discount coupon code."""
    code = re.sub(r"[^A-Z0-9_-]", "", payload.code.strip().upper())
    if len(code) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Coupon code must contain at least 3 letters/digits (A-Z, 0-9, -, _).",
        )
    if conn.execute("SELECT id FROM coupons WHERE UPPER(code) = ?", (code,)).fetchone():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Coupon code already exists.")
    if payload.assessment_id is not None:
        exists = conn.execute(
            "SELECT id FROM assessments WHERE id = ? AND type = 'mock_test'", (payload.assessment_id,)
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Selected mock test does not exist.")
    cur = conn.execute(
        """INSERT INTO coupons (code, discount_percent, max_uses, used_count, expires_at, assessment_id, is_active, created_at)
           VALUES (?, ?, ?, 0, ?, ?, 1, ?)""",
        (code, payload.discount_percent, payload.max_uses, payload.expires_at.strip(), payload.assessment_id, utc_now_iso()),
    )
    log_audit_event(conn, admin["id"], "create_coupon", "coupon", cur.lastrowid, f"{code} ({payload.discount_percent}%)")
    conn.commit()
    return {"id": cur.lastrowid, "code": code, "message": f"Coupon {code} created!"}


@router.patch("/coupons/{coupon_id}")
def toggle_coupon(
    coupon_id: int,
    payload: CouponToggleInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    cur = conn.execute("UPDATE coupons SET is_active = ? WHERE id = ?", (1 if payload.is_active else 0, coupon_id))
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coupon not found.")
    log_audit_event(conn, admin["id"], "toggle_coupon", "coupon", coupon_id, f"active={payload.is_active}")
    conn.commit()
    return {"message": "Coupon updated."}


@router.delete("/coupons/{coupon_id}")
def delete_coupon(
    coupon_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    cur = conn.execute("DELETE FROM coupons WHERE id = ?", (coupon_id,))
    if cur.rowcount == 0:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coupon not found.")
    log_audit_event(conn, admin["id"], "delete_coupon", "coupon", coupon_id)
    conn.commit()
    return {"message": "Coupon deleted."}


@router.get("/scholarship")
def get_admin_scholarship(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    row = conn.execute("SELECT * FROM scholarship_campaign WHERE id = 1").fetchone()
    if not row:
        return {"campaign": None}
    c = dict(row)
    try:
        c["syllabus_items"] = json.loads(c.get("syllabus_items") or "[]")
    except Exception:
        c["syllabus_items"] = []
    try:
        c["prizes"] = json.loads(c.get("prizes") or "[]")
    except Exception:
        c["prizes"] = []
    return {"campaign": c}


@router.put("/scholarship")
def update_admin_scholarship(
    payload: ScholarshipCampaignInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    clean_syl = [s.strip() for s in payload.syllabus_items if s.strip()][:20]
    clean_prz = [p.strip() for p in payload.prizes if p.strip()][:20]
    conn.execute(
        """UPDATE scholarship_campaign
           SET is_active = ?, badge_text = ?, title = ?, subtitle = ?, exam_date_iso = ?,
               duration_minutes = ?, mode = ?, syllabus_items = ?, prizes = ?,
               reward_coupon_hint = ?, registration_note = ?, updated_at = ?
           WHERE id = 1""",
        (
            1 if payload.is_active else 0,
            payload.badge_text.strip(),
            payload.title.strip(),
            payload.subtitle.strip(),
            payload.exam_date_iso.strip(),
            int(payload.duration_minutes),
            payload.mode.strip(),
            json.dumps(clean_syl),
            json.dumps(clean_prz),
            payload.reward_coupon_hint.strip(),
            payload.registration_note.strip(),
            utc_now_iso(),
        ),
    )
    log_audit_event(conn, admin["id"], "update_scholarship", "scholarship_campaign", 1)
    conn.commit()
    return {"message": "Scholarship test landing page updated!"}


@router.get("/certificates")
def list_admin_certificates(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    rows = conn.execute("SELECT * FROM certificates ORDER BY id DESC LIMIT 200").fetchall()
    return {"certificates": [dict(r) for r in rows]}


@router.post("/attempts/{attempt_id}/certificate")
def admin_issue_certificate(
    attempt_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Admin can issue a verified certificate for any completed attempt."""
    existing = conn.execute("SELECT * FROM certificates WHERE attempt_id = ?", (attempt_id,)).fetchone()
    if existing:
        return {"certificate": dict(existing), "newly_issued": False}
    att = conn.execute(
        """SELECT atp.*, u.name AS student_name, a.title AS assessment_title
           FROM attempts atp
           JOIN users u ON u.id = atp.student_id
           JOIN assessments a ON a.id = atp.assessment_id
           WHERE atp.id = ?""",
        (attempt_id,),
    ).fetchone()
    if not att or att["status"] == "in_progress":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Completed attempt not found.")
    tm = float(att["total_marks"] or 0.0)
    sc = float(att["score"] or 0.0)
    pct = round((sc / tm) * 100, 1) if tm > 0 else 0.0
    better = conn.execute(
        """SELECT COUNT(*) FROM attempts
           WHERE assessment_id = ? AND status != 'in_progress' AND score > ?""",
        (att["assessment_id"], sc),
    ).fetchone()[0]
    rank = int(better) + 1
    code = f"SM2-{datetime.now(timezone.utc).year}-{secrets.token_hex(3).upper()}"
    conn.execute(
        """INSERT INTO certificates
           (code, student_id, assessment_id, attempt_id, student_name, assessment_title,
            score, total_marks, percentage, rank, issued_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (code, int(att["student_id"]), int(att["assessment_id"]), attempt_id, att["student_name"], att["assessment_title"], sc, tm, pct, rank, utc_now_iso()),
    )
    log_audit_event(conn, admin["id"], "issue_certificate", "certificate", code, f"attempt_id={attempt_id}")
    conn.commit()
    row = conn.execute("SELECT * FROM certificates WHERE attempt_id = ?", (attempt_id,)).fetchone()
    return {"certificate": dict(row), "newly_issued": True}


@router.delete("/certificates/{cert_id}")
def admin_revoke_certificate(
    cert_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    row = conn.execute("SELECT code FROM certificates WHERE id = ?", (cert_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found.")
    conn.execute("DELETE FROM certificates WHERE id = ?", (cert_id,))
    log_audit_event(conn, admin["id"], "revoke_certificate", "certificate", row["code"])
    conn.commit()
    return {"message": "Certificate revoked."}


# ---------- Daily Question of the Day (QOTD) ----------
@router.get("/qotd")
def list_admin_qotd(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    rows = conn.execute(
        """SELECT q.*,
                  (SELECT COUNT(*) FROM qotd_answers qa WHERE qa.qotd_id = q.id) AS total_answers,
                  (SELECT COUNT(*) FROM qotd_answers qa WHERE qa.qotd_id = q.id AND qa.is_correct = 1) AS correct_answers
           FROM qotd_questions q ORDER BY q.q_date DESC LIMIT 60"""
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/qotd", status_code=status.HTTP_201_CREATED)
def upsert_admin_qotd(
    payload: QotdCreateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    now = utc_now_iso()
    conn.execute(
        """INSERT INTO qotd_questions
           (q_date, question_text, option_a, option_b, option_c, option_d,
            correct_option, explanation, topic, bonus_xp, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(q_date) DO UPDATE SET
             question_text = excluded.question_text,
             option_a = excluded.option_a,
             option_b = excluded.option_b,
             option_c = excluded.option_c,
             option_d = excluded.option_d,
             correct_option = excluded.correct_option,
             explanation = excluded.explanation,
             topic = excluded.topic,
             bonus_xp = excluded.bonus_xp""",
        (
            payload.q_date,
            payload.question_text.strip(),
            payload.option_a.strip(),
            payload.option_b.strip(),
            payload.option_c.strip(),
            payload.option_d.strip(),
            payload.correct_option.upper(),
            payload.explanation.strip(),
            payload.topic.strip(),
            payload.bonus_xp,
            admin["id"],
            now,
        ),
    )
    conn.commit()
    return {"message": f"Question of the Day saved for {payload.q_date}!"}


@router.post("/qotd/ai-generate", status_code=status.HTTP_201_CREATED)
def ai_generate_admin_qotd(
    payload: QotdAiInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    mcqs = generate_mcqs(topic=payload.topic, count=1, difficulty="Medium", exam_level=payload.exam_level, marks=1)
    q = mcqs[0]
    conn.execute(
        """INSERT INTO qotd_questions
           (q_date, question_text, option_a, option_b, option_c, option_d,
            correct_option, explanation, topic, bonus_xp, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(q_date) DO UPDATE SET
             question_text = excluded.question_text,
             option_a = excluded.option_a,
             option_b = excluded.option_b,
             option_c = excluded.option_c,
             option_d = excluded.option_d,
             correct_option = excluded.correct_option,
             explanation = excluded.explanation,
             topic = excluded.topic,
             bonus_xp = excluded.bonus_xp""",
        (
            payload.q_date, q["question_text"], q["option_a"], q["option_b"], q["option_c"], q["option_d"],
            q["correct_option"], q["explanation"], q.get("topic") or payload.topic.strip(), payload.bonus_xp,
            admin["id"], utc_now_iso(),
        ),
    )
    log_audit_event(conn, admin["id"], "ai_generate_qotd", "qotd", payload.q_date, payload.topic[:80])
    conn.commit()
    return {"question": q, "message": f"AI QOTD scheduled for {payload.q_date}!"}


@router.delete("/qotd/{qotd_id}")
def delete_admin_qotd(qotd_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    cur = conn.execute("DELETE FROM qotd_questions WHERE id = ?", (qotd_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QOTD not found.")
    return {"message": "QOTD deleted."}


# ---------- AI Flashcards & Formula Sheets ----------
@router.get("/flashcards")
def list_admin_flashcards(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    rows = conn.execute(
        "SELECT * FROM flashcard_decks WHERE owner_role = 'admin' ORDER BY id DESC LIMIT 100"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["cards"] = json.loads(d.pop("cards_json", "[]") or "[]")
        except Exception:
            d["cards"] = []
        out.append(d)
    return {"decks": out}


@router.post("/flashcards/ai-generate", status_code=status.HTTP_201_CREATED)
def admin_generate_flashcards(
    payload: AdminFlashcardAiInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    generated = generate_flashcards_and_formulas(
        chapter=payload.chapter,
        subject=payload.subject,
        exam_level=payload.exam_level,
        card_count=payload.card_count,
    )
    cur = conn.execute(
        """INSERT INTO flashcard_decks
           (owner_id, owner_role, title, subject, exam_level, target_all, cards_json, formula_sheet, created_at)
           VALUES (?, 'admin', ?, ?, ?, 1, ?, ?, ?)""",
        (
            admin["id"],
            generated["title"],
            payload.subject.strip(),
            payload.exam_level.strip(),
            json.dumps(generated["cards"]),
            generated["formula_sheet"],
            utc_now_iso(),
        ),
    )
    log_audit_event(conn, admin["id"], "ai_generate_flashcards", "flashcard_deck", cur.lastrowid, payload.chapter[:80])
    conn.commit()
    return {"id": cur.lastrowid, "deck": generated, "message": "Published AI Flashcard Deck & Formula Sheet to all students!"}


@router.delete("/flashcards/{deck_id}")
def delete_admin_flashcards(deck_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    cur = conn.execute("DELETE FROM flashcard_decks WHERE id = ?", (deck_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deck not found.")
    return {"message": "Flashcard deck deleted."}


# ---------- Student Tuition Fee Ledger, Receipts & Reminders ----------
def _next_receipt_no(conn: sqlite3.Connection) -> str:
    yr = datetime.now(timezone.utc).year
    token = secrets.token_hex(3).upper()
    return f"SMF-{yr}-{token}"


def _fee_status(amount_due: int, amount_paid: int) -> str:
    if amount_paid >= amount_due and amount_due > 0:
        return "paid"
    if amount_paid > 0:
        return "partial"
    return "due"


@router.get("/fees")
def list_admin_fees(
    status_filter: Optional[str] = None,
    student_id: Optional[int] = None,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    parts = []
    params: list = []
    if status_filter in ("due", "partial", "paid"):
        parts.append("f.status = ?")
        params.append(status_filter)
    if student_id is not None:
        parts.append("f.student_id = ?")
        params.append(int(student_id))
    where = f"WHERE {' AND '.join(parts)}" if parts else ""
    rows = conn.execute(
        f"""SELECT f.*, u.name AS student_name, u.email AS student_email, u.phone AS student_phone
            FROM fee_records f JOIN users u ON u.id = f.student_id
            {where}
            ORDER BY CASE f.status WHEN 'due' THEN 0 WHEN 'partial' THEN 1 ELSE 2 END, f.id DESC""",
        params,
    ).fetchall()
    items = []
    total_due = 0
    total_paid = 0
    paid_cnt = partial_cnt = due_cnt = 0
    for r in rows:
        d = dict(r)
        d["balance"] = max(0, int(d["amount_due"]) - int(d["amount_paid"]))
        total_due += int(d["amount_due"])
        total_paid += int(d["amount_paid"])
        if d["status"] == "paid":
            paid_cnt += 1
        elif d["status"] == "partial":
            partial_cnt += 1
        else:
            due_cnt += 1
        items.append(d)
    return {
        "fees": items,
        "summary": {
            "total_due": total_due,
            "total_collected": total_paid,
            "total_pending": max(0, total_due - total_paid),
            "paid_count": paid_cnt,
            "partial_count": partial_cnt,
            "due_count": due_cnt,
        },
    }


@router.post("/fees", status_code=status.HTTP_201_CREATED)
def create_admin_fees(
    payload: FeeCreateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Create a tuition fee entry for one student or bulk-generate for an entire batch group."""
    target_sids: list[int] = []
    if payload.student_id:
        row = conn.execute("SELECT id FROM users WHERE id = ? AND role = 'student'", (payload.student_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
        target_sids = [int(row["id"])]
    elif payload.group_id:
        g_rows = conn.execute(
            """SELECT u.id FROM users u JOIN student_groups sg ON sg.student_id = u.id
               WHERE sg.group_id = ? AND u.role = 'student' AND u.is_active = 1""",
            (payload.group_id,),
        ).fetchall()
        target_sids = [int(r["id"]) for r in g_rows]
        if not target_sids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No active students found in that group.")
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select a student or a batch group.")

    now = utc_now_iso()
    paid_amt = min(payload.amount_due, payload.amount_paid) if len(target_sids) == 1 else 0
    st = _fee_status(payload.amount_due, paid_amt)
    paid_at = now if st == "paid" else ""
    created_ids = []
    for sid in target_sids:
        cur = conn.execute(
            """INSERT INTO fee_records
               (receipt_no, student_id, month_label, title, amount_due, amount_paid, due_date,
                payment_mode, status, notes, paid_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                _next_receipt_no(conn), sid, payload.month_label.strip(), payload.title.strip(),
                payload.amount_due, paid_amt, payload.due_date.strip(), payload.payment_mode.strip(),
                st, payload.notes.strip(), paid_at, now, now,
            ),
        )
        created_ids.append(cur.lastrowid)
    log_audit_event(conn, admin["id"], "create_fees", "fee_record", ",".join(str(x) for x in created_ids[:10]), f"count={len(created_ids)} month={payload.month_label}")
    conn.commit()
    return {"created_count": len(created_ids), "message": f"Created {len(created_ids)} fee record(s)!"}


@router.patch("/fees/{fee_id}")
def update_admin_fee(
    fee_id: int,
    payload: FeeUpdateInput,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    row = conn.execute(
        """SELECT f.*, u.email AS student_email, u.name AS student_name
           FROM fee_records f JOIN users u ON u.id = f.student_id WHERE f.id = ?""",
        (fee_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fee record not found.")
    amt_due = int(row["amount_due"])
    amt_paid = min(amt_due, int(payload.amount_paid))
    new_status = _fee_status(amt_due, amt_paid)
    now = utc_now_iso()
    paid_at = (row["paid_at"] or now) if new_status == "paid" else ""
    conn.execute(
        """UPDATE fee_records
           SET amount_paid = ?, payment_mode = ?, status = ?, notes = ?, paid_at = ?, updated_at = ?
           WHERE id = ?""",
        (amt_paid, payload.payment_mode.strip(), new_status, payload.notes.strip(), paid_at, now, fee_id),
    )
    log_audit_event(conn, admin["id"], f"fee_{new_status}", "fee_record", row["receipt_no"], f"paid={amt_paid}/{amt_due}")
    conn.commit()
    if new_status == "paid":
        try:
            send_fee_reminder_email(
                row["student_email"], row["student_name"], row["month_label"], row["title"],
                amt_due, amt_paid, row["due_date"], row["receipt_no"],
            )
        except Exception:
            pass
    return {"status": new_status, "amount_paid": amt_paid, "message": f"Fee updated ({new_status.upper()})."}


@router.post("/fees/{fee_id}/remind")
def send_admin_fee_reminder(
    fee_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    row = conn.execute(
        """SELECT f.*, u.email AS student_email, u.name AS student_name
           FROM fee_records f JOIN users u ON u.id = f.student_id WHERE f.id = ?""",
        (fee_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fee record not found.")
    ok = send_fee_reminder_email(
        row["student_email"], row["student_name"], row["month_label"], row["title"],
        int(row["amount_due"]), int(row["amount_paid"]), row["due_date"], row["receipt_no"],
    )
    log_audit_event(conn, admin["id"], "fee_email_reminder", "fee_record", row["receipt_no"], f"sent={ok}")
    conn.commit()
    return {"sent": ok, "message": "Fee email sent via Brevo!" if ok else "Email could not be sent (check Brevo config)."}


@router.delete("/fees/{fee_id}")
def delete_admin_fee(
    fee_id: int,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    row = conn.execute("SELECT receipt_no FROM fee_records WHERE id = ?", (fee_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fee record not found.")
    conn.execute("DELETE FROM fee_records WHERE id = ?", (fee_id,))
    log_audit_event(conn, admin["id"], "delete_fee", "fee_record", row["receipt_no"])
    conn.commit()
    return {"message": "Fee record deleted."}


@router.get("/export/fees.csv")
def export_fees_csv(conn: sqlite3.Connection = Depends(get_db)) -> Response:
    rows = conn.execute(
        """SELECT f.*, u.name AS student_name, u.email AS student_email, u.phone AS student_phone
           FROM fee_records f JOIN users u ON u.id = f.student_id ORDER BY f.id DESC"""
    ).fetchall()
    csv_rows = [
        [
            r["receipt_no"], r["student_name"], r["student_email"], r["student_phone"],
            r["month_label"], r["title"], r["amount_due"], r["amount_paid"],
            max(0, int(r["amount_due"]) - int(r["amount_paid"])), r["status"],
            r["payment_mode"], r["due_date"], r["paid_at"], r["notes"],
        ]
        for r in rows
    ]
    return _csv_response(
        "tuition-fees.csv",
        ["Receipt No", "Student", "Email", "Phone", "Month", "Title", "Amount Due", "Amount Paid", "Balance", "Status", "Mode", "Due Date", "Paid At", "Notes"],
        csv_rows,
    )


@router.get("/audit-logs")
def list_audit_logs(limit: int = 100, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """List recent privileged admin audit log entries."""
    safe_limit = max(1, min(int(limit), 500))
    rows = conn.execute(
        """SELECT al.*, u.email AS actor_email
           FROM audit_logs al
           LEFT JOIN users u ON u.id = al.actor_id
           ORDER BY al.id DESC LIMIT ?""",
        (safe_limit,),
    ).fetchall()
    return {"audit_logs": [dict(r) for r in rows]}


@router.get("/site-content")
def get_site_content(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Fetch editable campus/helpline settings, solo educator bio, mentors, and track records."""
    row = conn.execute("SELECT * FROM site_settings WHERE id = 1").fetchone()
    settings = dict(row) if row else {}
    try:
        settings["teacher_achievements"] = json.loads(settings.get("teacher_achievements") or "[]")
    except Exception:
        settings["teacher_achievements"] = []
    settings["has_photo"] = bool(settings.get("teacher_photo_path"))

    mentors = [dict(r) for r in conn.execute("SELECT * FROM mentors ORDER BY id ASC").fetchall()]
    track_records = [dict(r) for r in conn.execute("SELECT * FROM track_records ORDER BY id ASC").fetchall()]
    return {"settings": settings, "mentors": mentors, "track_records": track_records}


@router.put("/settings")
def update_site_settings(
    payload: SiteSettingsUpdate,
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update Campus address, timings, helpline phone/WhatsApp/email, and announcement banner."""
    conn.execute(
        """UPDATE site_settings
           SET institute_name = ?, tagline = ?, announcement_text = ?,
               phone = ?, whatsapp = ?, email = ?, address = ?, timings = ?
           WHERE id = 1""",
        (
            payload.institute_name.strip(),
            payload.tagline.strip(),
            payload.announcement_text.strip(),
            payload.phone.strip(),
            payload.whatsapp.strip(),
            payload.email.strip(),
            payload.address.strip(),
            payload.timings.strip(),
        ),
    )
    log_audit_event(conn, admin["id"], "update_settings", "site_settings", 1)
    conn.commit()
    return {"message": "Campus & Helpline settings updated!"}


@router.put("/teacher-profile")
async def update_teacher_profile(
    teacher_name: str = Form(...),
    teacher_title: str = Form(...),
    teacher_qualification: str = Form(""),
    teacher_experience: str = Form(""),
    teacher_bio: str = Form(...),
    teacher_achievements_json: str = Form("[]"),
    photo: Optional[UploadFile] = File(default=None),
    admin: dict = Depends(require_admin),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update the solo educator's bio, achievements list, and optional photo."""
    old_row = conn.execute("SELECT teacher_photo_path FROM site_settings WHERE id = 1").fetchone()
    old_photo_path = old_row["teacher_photo_path"] if old_row else ""
    try:
        parsed = json.loads(teacher_achievements_json or "[]")
        achievements = [str(x).strip() for x in parsed if str(x).strip()]
    except Exception:
        achievements = [line.strip() for line in teacher_achievements_json.splitlines() if line.strip()]

    updates = [
        "teacher_name = ?",
        "teacher_title = ?",
        "teacher_qualification = ?",
        "teacher_experience = ?",
        "teacher_bio = ?",
        "teacher_achievements = ?",
    ]
    params: list = [
        teacher_name.strip(),
        teacher_title.strip(),
        teacher_qualification.strip(),
        teacher_experience.strip(),
        teacher_bio.strip(),
        json.dumps(achievements),
    ]
    new_photo_path = ""
    if photo and photo.filename:
        new_photo_path, _ = await save_upload_file(photo, "teacher", ALLOWED_IMAGE_EXTS)
        updates.append("teacher_photo_path = ?")
        params.append(new_photo_path)

    conn.execute(f"UPDATE site_settings SET {', '.join(updates)} WHERE id = 1", params)
    log_audit_event(conn, admin["id"], "update_teacher_profile", "site_settings", 1)
    conn.commit()
    if new_photo_path and old_photo_path and old_photo_path != new_photo_path:
        delete_bytes(old_photo_path)
    return {"message": "Teacher Bio & Achievements updated!"}


@router.post("/mentors", status_code=status.HTTP_201_CREATED)
def create_mentor(payload: MentorInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Add a mentor card."""
    cur = conn.execute(
        "INSERT INTO mentors (name, role_badge, qualification, bio, is_active) VALUES (?, ?, ?, ?, ?)",
        (payload.name.strip(), payload.role_badge.strip(), payload.qualification.strip(), payload.bio.strip(), 1 if payload.is_active else 0),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM mentors WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"mentor": dict(row), "message": "Mentor added!"}


@router.put("/mentors/{mentor_id}")
def update_mentor(mentor_id: int, payload: MentorInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Edit an existing mentor card."""
    cur = conn.execute(
        "UPDATE mentors SET name = ?, role_badge = ?, qualification = ?, bio = ?, is_active = ? WHERE id = ?",
        (payload.name.strip(), payload.role_badge.strip(), payload.qualification.strip(), payload.bio.strip(), 1 if payload.is_active else 0, mentor_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mentor not found.")
    row = conn.execute("SELECT * FROM mentors WHERE id = ?", (mentor_id,)).fetchone()
    return {"mentor": dict(row), "message": "Mentor updated!"}


@router.delete("/mentors/{mentor_id}")
def delete_mentor(mentor_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Delete a mentor card."""
    cur = conn.execute("DELETE FROM mentors WHERE id = ?", (mentor_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mentor not found.")
    return {"message": "Mentor deleted."}


@router.post("/track-records", status_code=status.HTTP_201_CREATED)
def create_track_record(payload: TrackRecordInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Add a student achievement or review to the Track Record section."""
    cur = conn.execute(
        "INSERT INTO track_records (badge, title_name, description, is_active) VALUES (?, ?, ?, ?)",
        (payload.badge.strip(), payload.title_name.strip(), payload.description.strip(), 1 if payload.is_active else 0),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM track_records WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"track_record": dict(row), "message": "Track record added!"}


@router.put("/track-records/{record_id}")
def update_track_record(record_id: int, payload: TrackRecordInput, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Edit a track record entry."""
    cur = conn.execute(
        "UPDATE track_records SET badge = ?, title_name = ?, description = ?, is_active = ? WHERE id = ?",
        (payload.badge.strip(), payload.title_name.strip(), payload.description.strip(), 1 if payload.is_active else 0, record_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track record not found.")
    row = conn.execute("SELECT * FROM track_records WHERE id = ?", (record_id,)).fetchone()
    return {"track_record": dict(row), "message": "Track record updated!"}


@router.delete("/track-records/{record_id}")
def delete_track_record(record_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Delete a track record entry."""
    cur = conn.execute("DELETE FROM track_records WHERE id = ?", (record_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track record not found.")
    return {"message": "Track record deleted."}
