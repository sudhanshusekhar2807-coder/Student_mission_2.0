"""Public website, authentication, and shared session endpoints."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import (
    check_rate_limit_db,
    clear_rate_limit_db,
    clear_session_cookie,
    get_client_ip,
    hash_password,
    is_production,
    record_rate_limit_hit_db,
    set_session_cookie,
    verify_password,
)
from app.database import get_db, utc_now_iso
from app.deps import get_current_user, get_optional_user, get_student_group_ids, serve_stored_file

router = APIRouter(prefix="/api", tags=["public"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=100)
    requested_group_id: Optional[int] = None


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=100)
    expected_role: Optional[str] = Field(default=None, pattern="^(student|admin)$")


class EnquiryRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=8, max_length=20)
    target_program: str = Field(..., min_length=2, max_length=120)
    mode: str = Field(default="Offline", max_length=40)
    message: str = Field(default="", max_length=1000)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=100)
    new_password: str = Field(..., min_length=8, max_length=100)


@router.get("/public/overview")
def public_overview(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Return public courses, public notices, groups, and live institute stats."""
    course_rows = conn.execute(
        "SELECT id, title, category, target_audience, duration, mode, timing, highlights, badge FROM courses WHERE is_active = 1 ORDER BY id ASC"
    ).fetchall()
    courses = []
    for row in course_rows:
        item = dict(row)
        try:
            item["highlights"] = json.loads(item["highlights"])
        except Exception:
            item["highlights"] = []
        courses.append(item)

    public_notices = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, body, priority, created_at FROM notices WHERE target_all = 1 ORDER BY id DESC LIMIT 6"
        ).fetchall()
    ]
    groups = [
        dict(r)
        for r in conn.execute("SELECT id, name, description FROM groups ORDER BY id ASC").fetchall()
    ]

    student_count = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'student'").fetchone()[0]
    quiz_count = conn.execute("SELECT COUNT(*) FROM assessments WHERE type = 'quiz' AND is_published = 1").fetchone()[0]
    mock_count = conn.execute("SELECT COUNT(*) FROM assessments WHERE type = 'mock_test' AND is_published = 1").fetchone()[0]

    settings_row = conn.execute("SELECT * FROM site_settings WHERE id = 1").fetchone()
    settings = dict(settings_row) if settings_row else {}
    try:
        achievements = json.loads(settings.get("teacher_achievements") or "[]")
    except Exception:
        achievements = []

    mentors = [
        dict(r)
        for r in conn.execute("SELECT id, name, role_badge, qualification, bio FROM mentors WHERE is_active = 1 ORDER BY id ASC").fetchall()
    ]
    track_records = [
        dict(r)
        for r in conn.execute("SELECT id, badge, title_name, description FROM track_records WHERE is_active = 1 ORDER BY id ASC").fetchall()
    ]

    return {
        "institute": {
            "name": settings.get("institute_name", "Student Mission 2.0"),
            "tagline": settings.get("tagline", "Disciplined Mentorship, Timed Practice & Real Exam Readiness"),
            "announcement_text": settings.get("announcement_text", ""),
            "phone": settings.get("phone", "+91 98000 00001"),
            "whatsapp": settings.get("whatsapp", "919800000001"),
            "email": settings.get("email", "admissions@studentmission.in"),
            "address": settings.get("address", "2nd Floor, Mission Knowledge Tower, Main Market Road"),
            "timings": settings.get("timings", "Mon – Sat: 7:30 AM – 7:30 PM"),
        },
        "teacher_profile": {
            "name": settings.get("teacher_name", "Rajesh Kumar"),
            "title": settings.get("teacher_title", "Founder & Lead Educator"),
            "qualification": settings.get("teacher_qualification", ""),
            "experience": settings.get("teacher_experience", ""),
            "bio": settings.get("teacher_bio", ""),
            "achievements": achievements,
            "has_photo": bool(settings.get("teacher_photo_path")),
        },
        "mentors": mentors,
        "track_records": track_records,
        "courses": courses,
        "public_notices": public_notices,
        "groups": groups,
        "stats": {
            "students": student_count,
            "quizzes": quiz_count,
            "mock_tests": mock_count,
        },
    }


@router.get("/public/teacher-photo")
def get_teacher_photo(conn: sqlite3.Connection = Depends(get_db)) -> Response:
    """Serve the educator's uploaded profile photo."""
    row = conn.execute("SELECT teacher_photo_path FROM site_settings WHERE id = 1").fetchone()
    if not row or not row["teacher_photo_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher photo not uploaded.")
    return serve_stored_file(row["teacher_photo_path"])


@router.post("/public/enquiries", status_code=status.HTTP_201_CREATED)
def submit_enquiry(
    payload: EnquiryRequest,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Store a public demo class or admission enquiry."""
    ip = get_client_ip(request)
    enq_key = f"enq:{ip}"
    check_rate_limit_db(
        conn,
        enq_key,
        max_attempts=10,
        window_seconds=3600,
        detail="Too many enquiries submitted from this network. Please try again later.",
    )
    now = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO enquiries (name, phone, target_program, mode, message, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (payload.name.strip(), payload.phone.strip(), payload.target_program.strip(), payload.mode.strip(), payload.message.strip(), now),
    )
    conn.commit()
    record_rate_limit_hit_db(conn, enq_key, window_seconds=3600)
    return {"id": cur.lastrowid, "message": "Enquiry submitted! Our academic counselor will reach out shortly."}


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register_student(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Register a new student account (admin controls restricted group assignments; optional initial batch request)."""
    ip = get_client_ip(request)
    reg_key = f"reg:{ip}"
    check_rate_limit_db(
        conn,
        reg_key,
        max_attempts=8,
        window_seconds=3600,
        detail="Too many accounts created from this network. Please try again later.",
    )
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")
    existing = conn.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")

    now = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO users (name, email, phone, password_hash, role, is_active, token_version, created_at) VALUES (?, ?, ?, ?, 'student', 1, 1, ?)",
        (payload.name.strip(), email, payload.phone.strip(), hash_password(payload.password), now),
    )
    student_id = cur.lastrowid
    conn.commit()
    record_rate_limit_hit_db(conn, reg_key, window_seconds=3600)

    set_session_cookie(response, student_id, "student", token_version=1)
    return {
        "user": {
            "id": student_id,
            "name": payload.name.strip(),
            "email": email,
            "phone": payload.phone.strip(),
            "role": "student",
            "group_ids": [],
        },
        "message": "Student account created! Ask Admin to assign you to your batch group for batch-specific content.",
    }


@router.get("/auth/config")
def auth_config() -> dict:
    """Return environment flags for login UI behavior."""
    return {"show_demo_hints": not is_production()}


@router.post("/auth/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Authenticate an admin or student and set session cookie."""
    email = payload.email.strip().lower()
    client_ip = get_client_ip(request)
    ip_rate_key = f"login:ip:{client_ip}:{email}"
    acct_rate_key = f"login:acct:{email}"
    check_rate_limit_db(
        conn,
        ip_rate_key,
        max_attempts=10,
        window_seconds=900,
        detail="Too many failed login attempts. Please try again in 15 minutes.",
    )
    check_rate_limit_db(
        conn,
        acct_rate_key,
        max_attempts=20,
        window_seconds=900,
        detail="Too many failed login attempts for this account. Please try again in 15 minutes.",
    )

    row = conn.execute("SELECT * FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
    if not row or not verify_password(payload.password, row["password_hash"]):
        record_rate_limit_hit_db(conn, ip_rate_key, window_seconds=900)
        record_rate_limit_hit_db(conn, acct_rate_key, window_seconds=900)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    if not row["is_active"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account has been deactivated by Admin.")
    if payload.expected_role and row["role"] != payload.expected_role:
        if payload.expected_role == "student":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This is an Admin account. Please sign in at the Admin Panel instead.",
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This is a Student account. Please sign in at the Student Portal instead.",
        )

    clear_rate_limit_db(conn, ip_rate_key)
    clear_rate_limit_db(conn, acct_rate_key)
    token_version = int(row["token_version"] or 1)
    set_session_cookie(response, int(row["id"]), row["role"], token_version=token_version)
    group_ids = get_student_group_ids(conn, int(row["id"])) if row["role"] == "student" else []
    return {
        "user": {
            "id": int(row["id"]),
            "name": row["name"],
            "email": row["email"],
            "phone": row["phone"],
            "role": row["role"],
            "group_ids": group_ids,
        }
    }


@router.post("/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    user: dict = Depends(get_current_user),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Allow signed-in Admin or Student to rotate their password and revoke old sessions."""
    row = conn.execute("SELECT password_hash, token_version FROM users WHERE id = ?", (user["id"],)).fetchone()
    if not row or not verify_password(payload.current_password, row["password_hash"]):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
    next_tv = int(row["token_version"] or 1) + 1
    conn.execute(
        "UPDATE users SET password_hash = ?, token_version = ? WHERE id = ?",
        (hash_password(payload.new_password), next_tv, user["id"]),
    )
    conn.commit()
    set_session_cookie(response, int(user["id"]), user["role"], token_version=next_tv)
    return {"message": "Password updated successfully!"}


@router.post("/auth/logout")
def logout(
    response: Response,
    user: Optional[dict] = Depends(get_optional_user),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Revoke current session token server-side and clear session cookie."""
    if user:
        conn.execute(
            "UPDATE users SET token_version = COALESCE(token_version, 1) + 1 WHERE id = ?",
            (user["id"],),
        )
        conn.commit()
    clear_session_cookie(response)
    return {"message": "Logged out."}


@router.get("/auth/me")
def current_user(
    user: Optional[dict] = Depends(get_optional_user),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Return currently signed-in user info with assigned group details."""
    if not user:
        return {"user": None}
    groups = []
    if user["role"] == "student":
        rows = conn.execute(
            """SELECT g.id, g.name FROM groups g
               JOIN student_groups sg ON sg.group_id = g.id
               WHERE sg.student_id = ? ORDER BY g.id ASC""",
            (user["id"],),
        ).fetchall()
        groups = [dict(r) for r in rows]
    return {"user": {**user, "groups": groups}}
