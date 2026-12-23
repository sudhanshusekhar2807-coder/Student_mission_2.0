"""Public website, authentication, and shared session endpoints."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.auth import (
    check_rate_limit_db,
    clear_rate_limit_db,
    clear_session_cookie,
    get_client_ip,
    hash_otp_code,
    hash_password,
    is_production,
    record_rate_limit_hit_db,
    set_session_cookie,
    verify_otp_code,
    verify_password,
)
from app.database import get_db, utc_now_iso
from app.deps import get_current_user, get_optional_user, get_student_group_ids, serve_stored_file
from app.email_service import is_email_configured, send_otp_email
from app.turnstile import get_turnstile_sitekey, is_turnstile_enabled, verify_turnstile_token

router = APIRouter(prefix="/api", tags=["public"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
OTP_TTL_SECONDS = 600  # 10 minutes
OTP_MAX_ATTEMPTS = 5
DPDP_POLICY_VERSION = "2026-12-22"


class SendRegisterOtpRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=100)
    consent_accepted: bool = False
    guardian_consent: bool = False
    cf_turnstile_response: str = Field(default="", alias="cf-turnstile-response")


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=100)
    otp_code: str = Field(..., pattern=r"^\d{6}$")
    consent_accepted: bool = False
    guardian_consent: bool = False
    requested_group_id: Optional[int] = None


class ForgotPasswordSendOtpRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    email: str = Field(..., min_length=5, max_length=120)
    expected_role: Optional[str] = Field(default=None, pattern=r"^(student|admin)$")
    cf_turnstile_response: str = Field(default="", alias="cf-turnstile-response")


class ForgotPasswordResetRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    otp_code: str = Field(..., pattern=r"^\d{6}$")
    new_password: str = Field(..., min_length=8, max_length=100)
    expected_role: Optional[str] = Field(default=None, pattern=r"^(student|admin)$")


class LoginRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=100)
    expected_role: Optional[str] = Field(default=None, pattern="^(student|admin)$")
    cf_turnstile_response: str = Field(default="", alias="cf-turnstile-response")


class EnquiryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=8, max_length=20)
    target_program: str = Field(..., min_length=2, max_length=120)
    mode: str = Field(default="Offline", max_length=40)
    message: str = Field(default="", max_length=1000)
    cf_turnstile_response: str = Field(default="", alias="cf-turnstile-response")


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=100)
    new_password: str = Field(..., min_length=8, max_length=100)


@router.get("/public/scholarship")
def public_scholarship(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Return active Open Scholarship Test campaign details and institute contact info."""
    row = conn.execute("SELECT * FROM scholarship_campaign WHERE id = 1").fetchone()
    campaign = dict(row) if row else None
    if campaign:
        try:
            campaign["syllabus_items"] = json.loads(campaign.get("syllabus_items") or "[]")
        except Exception:
            campaign["syllabus_items"] = []
        try:
            campaign["prizes"] = json.loads(campaign.get("prizes") or "[]")
        except Exception:
            campaign["prizes"] = []
    settings_row = conn.execute(
        "SELECT institute_name, phone, whatsapp, email, address FROM site_settings WHERE id = 1"
    ).fetchone()
    return {
        "campaign": campaign,
        "institute": dict(settings_row) if settings_row else {},
    }


@router.get("/public/verify/{code}")
def verify_certificate_public(code: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Publicly verify an authentic Student Mission 2.0 certificate without exposing PII."""
    clean_code = code.strip().upper()
    if len(clean_code) < 5 or len(clean_code) > 40:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found.")
    row = conn.execute(
        """SELECT code, student_name, assessment_title, score, total_marks, percentage, rank, issued_at
           FROM certificates WHERE UPPER(code) = ?""",
        (clean_code,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No authentic certificate found for this ID.")
    s_row = conn.execute("SELECT institute_name, teacher_name, teacher_title FROM site_settings WHERE id = 1").fetchone()
    return {
        "verified": True,
        "certificate": dict(row),
        "institute_name": s_row["institute_name"] if s_row else "Student Mission 2.0",
        "signatory_name": s_row["teacher_name"] if s_row else "Director",
        "signatory_title": s_row["teacher_title"] if s_row else "Founder & Lead Educator",
    }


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
    verify_turnstile_token(payload.cf_turnstile_response, expected_action="enquiry", remote_ip=ip)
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


def _issue_otp(conn: sqlite3.Connection, email: str, purpose: str) -> str:
    """Invalidate previous unconsumed OTPs for (email, purpose) and store a newly generated hashed OTP."""
    norm_email = email.strip().lower()
    now_ts = int(time.time())
    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = now_ts + OTP_TTL_SECONDS
    # Opportunistic pruning keeps otp_codes and rate_limits bounded on serverless DBs
    conn.execute("DELETE FROM otp_codes WHERE expires_at < ?", (now_ts - 86400,))
    conn.execute("DELETE FROM rate_limits WHERE created_at < ?", (now_ts - 86400,))
    conn.execute(
        "UPDATE otp_codes SET consumed = 1 WHERE LOWER(email) = ? AND purpose = ? AND consumed = 0",
        (norm_email, purpose),
    )
    conn.execute(
        """INSERT INTO otp_codes (email, purpose, code_hash, attempts, expires_at, consumed, created_at)
           VALUES (?, ?, ?, 0, ?, 0, ?)""",
        (norm_email, purpose, hash_otp_code(norm_email, purpose, code), expires_at, utc_now_iso()),
    )
    conn.commit()
    return code


def _consume_and_verify_otp(conn: sqlite3.Connection, email: str, purpose: str, otp_code: str) -> None:
    """Verify the latest active OTP with expiry and max-attempt lockout."""
    norm_email = email.strip().lower()
    row = conn.execute(
        """SELECT * FROM otp_codes
           WHERE LOWER(email) = ? AND purpose = ? AND consumed = 0
           ORDER BY id DESC LIMIT 1""",
        (norm_email, purpose),
    ).fetchone()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active OTP found. Please request a new OTP.",
        )
    if int(time.time()) > int(row["expires_at"]):
        conn.execute("UPDATE otp_codes SET consumed = 1 WHERE id = ?", (row["id"],))
        conn.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OTP has expired. Please request a new OTP.",
        )
    if int(row["attempts"]) >= OTP_MAX_ATTEMPTS:
        conn.execute("UPDATE otp_codes SET consumed = 1 WHERE id = ?", (row["id"],))
        conn.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many incorrect OTP attempts. Please request a new OTP.",
        )
    if not verify_otp_code(norm_email, purpose, otp_code, row["code_hash"]):
        next_attempts = int(row["attempts"]) + 1
        consumed = 1 if next_attempts >= OTP_MAX_ATTEMPTS else 0
        conn.execute(
            "UPDATE otp_codes SET attempts = ?, consumed = ? WHERE id = ?",
            (next_attempts, consumed, row["id"]),
        )
        conn.commit()
        remaining = max(0, OTP_MAX_ATTEMPTS - next_attempts)
        if remaining == 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many incorrect OTP attempts. Please request a new OTP.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid OTP code. {remaining} attempt(s) remaining.",
        )
    conn.execute("UPDATE otp_codes SET consumed = 1 WHERE id = ?", (row["id"],))


@router.post("/auth/register/send-otp")
def send_register_otp(
    payload: SendRegisterOtpRequest,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Send a real 6-digit email verification OTP before creating a student account."""
    if not payload.consent_accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please accept the Terms & Conditions, Privacy Policy, and Data Usage Notice to continue.",
        )
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")
    phone_digits = re.sub(r"\D", "", payload.phone)
    if not (10 <= len(phone_digits) <= 15):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid 10-digit mobile number.")

    ip = get_client_ip(request)
    verify_turnstile_token(payload.cf_turnstile_response, expected_action="register_otp", remote_ip=ip)
    ip_key = f"otp:reg:ip:{ip}"
    email_key = f"otp:reg:em:{email}"
    global_key = "otp:global:day"
    check_rate_limit_db(
        conn, global_key, max_attempts=250, window_seconds=86400,
        detail="Daily email OTP limit reached. Please try again tomorrow or contact Admin.",
    )
    check_rate_limit_db(
        conn, ip_key, max_attempts=8, window_seconds=600,
        detail="Too many OTP requests from this network. Please try again in 10 minutes.",
    )
    check_rate_limit_db(
        conn, email_key, max_attempts=3, window_seconds=600,
        detail="OTP already sent recently. Please check your inbox or wait 10 minutes.",
    )

    if conn.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email,)).fetchone():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")

    code = _issue_otp(conn, email, "register")
    delivered = send_otp_email(email, code, purpose="register", recipient_name=payload.name.strip())
    record_rate_limit_hit_db(conn, global_key, window_seconds=86400)
    record_rate_limit_hit_db(conn, ip_key, window_seconds=600)
    record_rate_limit_hit_db(conn, email_key, window_seconds=600)

    resp: dict = {"message": f"A 6-digit verification OTP has been sent to {email}. Check your inbox (and Spam folder)."}
    if not delivered and not is_production() and os.environ.get("SM_ALLOW_DEV_OTP", "").lower() in ("true", "1", "yes"):
        resp["dev_otp"] = code
    return resp


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register_student(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Verify email OTP and register a new student account."""
    if not payload.consent_accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please accept the Terms & Conditions, Privacy Policy, and Data Usage Notice to create an account.",
        )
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

    _consume_and_verify_otp(conn, email, "register", payload.otp_code)

    now = utc_now_iso()
    cur = conn.execute(
        """INSERT INTO users (
               name, email, phone, password_hash, role, is_active, token_version,
               consent_accepted, consent_at, consent_version, is_minor_guardian_consent, created_at
           ) VALUES (?, ?, ?, ?, 'student', 1, 1, 1, ?, ?, ?, ?)""",
        (
            payload.name.strip(),
            email,
            payload.phone.strip(),
            hash_password(payload.password),
            now,
            DPDP_POLICY_VERSION,
            1 if payload.guardian_consent else 0,
            now,
        ),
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
        "message": "Email verified and student account created! Ask Admin to assign you to your batch group for batch-specific content.",
    }


@router.post("/auth/forgot-password/send-otp")
def send_forgot_password_otp(
    payload: ForgotPasswordSendOtpRequest,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Send a password reset OTP email without revealing whether the account exists."""
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")

    ip = get_client_ip(request)
    fp_action = "admin_forgot_otp" if payload.expected_role == "admin" else "forgot_password_otp"
    verify_turnstile_token(payload.cf_turnstile_response, expected_action=fp_action, remote_ip=ip)
    ip_key = f"otp:rst:ip:{ip}"
    email_key = f"otp:rst:em:{email}"
    global_key = "otp:global:day"
    check_rate_limit_db(
        conn, global_key, max_attempts=250, window_seconds=86400,
        detail="Daily email OTP limit reached. Please try again tomorrow or contact Admin.",
    )
    check_rate_limit_db(
        conn, ip_key, max_attempts=10, window_seconds=600,
        detail="Too many reset requests from this network. Please try again in 10 minutes.",
    )
    check_rate_limit_db(
        conn, email_key, max_attempts=3, window_seconds=600,
        detail="A reset OTP was already requested recently. Please check your inbox or wait 10 minutes.",
    )
    record_rate_limit_hit_db(conn, ip_key, window_seconds=600)
    record_rate_limit_hit_db(conn, email_key, window_seconds=600)

    generic_msg = "If an account exists for this email, a 6-digit password reset OTP has been sent. Check your inbox (and Spam folder)."
    row = conn.execute("SELECT id, name, role, is_active FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
    if not row or not row["is_active"]:
        return {"message": generic_msg}
    if payload.expected_role and row["role"] != payload.expected_role:
        return {"message": generic_msg}

    code = _issue_otp(conn, email, "reset_password")
    delivered = send_otp_email(email, code, purpose="reset_password", recipient_name=row["name"])
    record_rate_limit_hit_db(conn, global_key, window_seconds=86400)
    resp: dict = {"message": generic_msg}
    if not delivered and not is_production() and os.environ.get("SM_ALLOW_DEV_OTP", "").lower() in ("true", "1", "yes"):
        resp["dev_otp"] = code
    return resp


@router.post("/auth/forgot-password/reset")
def reset_password_with_otp(
    payload: ForgotPasswordResetRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Verify reset OTP, update password, and revoke all existing sessions."""
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")

    row = conn.execute("SELECT id, role, is_active, token_version FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
    if row and row["is_active"] and payload.expected_role and row["role"] != payload.expected_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please use the matching portal to reset this account's password.",
        )

    _consume_and_verify_otp(conn, email, "reset_password", payload.otp_code)

    if not row or not row["is_active"]:
        conn.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP.")

    next_tv = int(row["token_version"] or 1) + 1
    conn.execute(
        "UPDATE users SET password_hash = ?, token_version = ? WHERE id = ?",
        (hash_password(payload.new_password), next_tv, row["id"]),
    )
    conn.commit()
    clear_rate_limit_db(conn, f"login:acct:{email}")
    return {"message": "Password reset successfully! Please sign in with your new password."}


@router.get("/auth/config")
def auth_config() -> dict:
    """Return environment flags for login UI behavior."""
    return {
        "show_demo_hints": not is_production(),
        "email_otp_enabled": is_email_configured() or not is_production(),
        "turnstile_enabled": is_turnstile_enabled(),
        "turnstile_sitekey": get_turnstile_sitekey() if is_turnstile_enabled() else "",
    }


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
    login_action = "admin_login" if payload.expected_role == "admin" else "student_login"
    verify_turnstile_token(payload.cf_turnstile_response, expected_action=login_action, remote_ip=client_ip)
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
        max_attempts=50,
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
