"""Student Portal endpoints: group-filtered notices/materials, timed quizzes, and paid mock tests with QR unlock."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.database import get_db, utc_now_iso
from app.deps import (
    ALLOWED_PAYMENT_IMAGE_EXTS,
    finalize_attempt,
    get_student_group_ids,
    parse_iso_utc,
    require_student,
    save_upload_file,
    serve_stored_file,
    student_can_access,
)

router = APIRouter(prefix="/api/student", tags=["student"], dependencies=[Depends(require_student)])

SUBMIT_GRACE_SECONDS = 10


class SaveAnswersRequest(BaseModel):
    answers: dict[int, Optional[str]] = Field(default_factory=dict)


def _group_filter_clause(group_ids: list[int], link_table: str, fk_col: str, item_alias: str) -> tuple[str, list]:
    if not group_ids:
        return f"({item_alias}.target_all = 1)", []
    placeholders = ",".join("?" for _ in group_ids)
    clause = (
        f"({item_alias}.target_all = 1 OR EXISTS ("
        f"SELECT 1 FROM {link_table} lg WHERE lg.{fk_col} = {item_alias}.id AND lg.group_id IN ({placeholders})))"
    )
    return clause, list(group_ids)


def _auto_close_if_expired(conn: sqlite3.Connection, attempt_row: sqlite3.Row) -> dict:
    if attempt_row["status"] != "in_progress":
        return dict(attempt_row)
    now = datetime.now(timezone.utc)
    expires_at = parse_iso_utc(attempt_row["expires_at"])
    if now > expires_at + timedelta(seconds=SUBMIT_GRACE_SECONDS):
        return finalize_attempt(conn, int(attempt_row["id"]), timed_out=True)
    return dict(attempt_row)


@router.get("/dashboard")
def student_dashboard(
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Return student's groups, targeted notices, study materials, timed quizzes, and paid mock tests."""
    sid = int(student["id"])
    group_rows = conn.execute(
        """SELECT g.id, g.name, g.description FROM groups g
           JOIN student_groups sg ON sg.group_id = g.id
           WHERE sg.student_id = ? ORDER BY g.id ASC""",
        (sid,),
    ).fetchall()
    groups = [dict(g) for g in group_rows]
    group_ids = [int(g["id"]) for g in groups]

    # Targeted notices
    n_clause, n_params = _group_filter_clause(group_ids, "notice_groups", "notice_id", "n")
    notices = [
        dict(r)
        for r in conn.execute(
            f"SELECT n.* FROM notices n WHERE {n_clause} ORDER BY n.id DESC",
            n_params,
        ).fetchall()
    ]

    # Targeted materials
    m_clause, m_params = _group_filter_clause(group_ids, "material_groups", "material_id", "m")
    materials = [
        dict(r)
        for r in conn.execute(
            f"SELECT m.* FROM materials m WHERE {m_clause} ORDER BY m.id DESC",
            m_params,
        ).fetchall()
    ]

    # Targeted published assessments
    a_clause, a_params = _group_filter_clause(group_ids, "assessment_groups", "assessment_id", "a")
    assessment_rows = conn.execute(
        f"""SELECT a.*,
                   (SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id) AS question_count
            FROM assessments a
            WHERE a.is_published = 1 AND {a_clause}
            ORDER BY a.id DESC""",
        a_params,
    ).fetchall()

    # Load student's payments and attempts
    pay_rows = conn.execute(
        "SELECT * FROM mock_payments WHERE student_id = ? ORDER BY id DESC",
        (sid,),
    ).fetchall()
    latest_pay_by_test: dict[int, dict] = {}
    for pr in pay_rows:
        aid = int(pr["assessment_id"])
        if aid not in latest_pay_by_test:
            latest_pay_by_test[aid] = dict(pr)

    attempt_rows = conn.execute(
        "SELECT * FROM attempts WHERE student_id = ? ORDER BY id DESC",
        (sid,),
    ).fetchall()
    attempts_by_test: dict[int, list[dict]] = {}
    for ar in attempt_rows:
        closed_or_open = _auto_close_if_expired(conn, ar)
        attempts_by_test.setdefault(int(ar["assessment_id"]), []).append(closed_or_open)

    quizzes = []
    mock_tests = []
    for a in assessment_rows:
        aid = int(a["id"])
        item = dict(a)
        item["has_qr"] = bool(a["qr_image_path"])
        my_attempts = attempts_by_test.get(aid, [])
        completed = [at for at in my_attempts if at["status"] != "in_progress"]
        in_prog = next((at for at in my_attempts if at["status"] == "in_progress"), None)
        item["attempts"] = my_attempts
        item["completed_count"] = len(completed)
        item["best_score"] = max((at["score"] for at in completed), default=None)
        item["in_progress_attempt_id"] = in_prog["id"] if in_prog else None

        if a["type"] == "quiz":
            item["can_start"] = (a["allow_retakes"] == 1 or len(completed) == 0 or in_prog is not None) and a["question_count"] > 0
            quizzes.append(item)
        else:
            pay = latest_pay_by_test.get(aid)
            pay_status = pay["status"] if pay else "none"
            item["payment_status"] = pay_status
            item["payment_note"] = pay["admin_note"] if pay else ""
            item["utr_number"] = pay["utr_number"] if pay else ""
            item["is_unlocked"] = (pay_status == "approved") or (int(a["price_inr"]) == 0)
            item["can_start"] = item["is_unlocked"] and a["question_count"] > 0
            mock_tests.append(item)

    return {
        "student": {**student, "groups": groups},
        "notices": notices,
        "materials": materials,
        "quizzes": quizzes,
        "mock_tests": mock_tests,
    }


@router.get("/materials/{material_id}/download")
def download_material(
    material_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    """Download study material file only if student is in the target audience."""
    row = conn.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study material not found.")
    if not student_can_access(conn, int(student["id"]), row["target_all"], "material_groups", "material_id", material_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this group material.")
    return serve_stored_file(row["file_path"], download_filename=row["original_filename"] or "material")


@router.get("/mock-tests/{assessment_id}/qr")
def get_mock_test_qr(
    assessment_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    """Serve the specific payment QR code for a mock test."""
    row = conn.execute(
        "SELECT * FROM assessments WHERE id = ? AND type = 'mock_test' AND is_published = 1",
        (assessment_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mock test not found.")
    if not student_can_access(conn, int(student["id"]), row["target_all"], "assessment_groups", "assessment_id", assessment_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Mock test not available for your group.")
    return serve_stored_file(row["qr_image_path"])


@router.post("/mock-tests/{assessment_id}/pay", status_code=status.HTTP_201_CREATED)
async def submit_mock_payment(
    assessment_id: int,
    utr_number: str = Form(...),
    screenshot: UploadFile = File(...),
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Submit QR payment UTR and screenshot for Admin approval."""
    sid = int(student["id"])
    utr = utr_number.strip()
    if len(utr) < 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid Transaction / UTR ID (at least 6 characters).")

    test_row = conn.execute(
        "SELECT * FROM assessments WHERE id = ? AND type = 'mock_test' AND is_published = 1",
        (assessment_id,),
    ).fetchone()
    if not test_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mock test not found.")
    if not student_can_access(conn, sid, test_row["target_all"], "assessment_groups", "assessment_id", assessment_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Mock test not available for your group.")

    existing = conn.execute(
        "SELECT status FROM mock_payments WHERE student_id = ? AND assessment_id = ? ORDER BY id DESC LIMIT 1",
        (sid, assessment_id),
    ).fetchone()
    if existing and existing["status"] == "approved":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You already have unlimited access to this mock test.")
    if existing and existing["status"] == "pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your payment proof is already pending Admin approval.")

    dup_utr = conn.execute(
        "SELECT id FROM mock_payments WHERE LOWER(utr_number) = LOWER(?) AND status IN ('pending', 'approved')",
        (utr,),
    ).fetchone()
    if dup_utr:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This Transaction / UTR ID has already been submitted. Please verify your UTR.",
        )

    screenshot_path, _ = await save_upload_file(screenshot, "payments", ALLOWED_PAYMENT_IMAGE_EXTS)
    try:
        cur = conn.execute(
            """INSERT INTO mock_payments
               (student_id, assessment_id, amount_inr, utr_number, screenshot_path, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (sid, assessment_id, int(test_row["price_inr"]), utr, screenshot_path, utc_now_iso()),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if "IntegrityError" in type(exc).__name__ or "UniqueViolation" in type(exc).__name__:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Transaction / UTR ID has already been submitted. Please verify your UTR.",
            )
        raise
    return {
        "payment_id": cur.lastrowid,
        "status": "pending",
        "message": "Payment proof submitted! Once Admin approves, you will get unlimited attempts for this mock test.",
    }


def _build_attempt_payload(conn: sqlite3.Connection, attempt: dict, include_answers_key: bool) -> dict:
    assessment = conn.execute("SELECT * FROM assessments WHERE id = ?", (attempt["assessment_id"],)).fetchone()
    q_rows = conn.execute(
        "SELECT * FROM questions WHERE assessment_id = ? ORDER BY sort_order ASC, id ASC",
        (attempt["assessment_id"],),
    ).fetchall()
    saved_rows = conn.execute(
        "SELECT question_id, selected_option, is_correct FROM attempt_answers WHERE attempt_id = ?",
        (attempt["id"],),
    ).fetchall()
    saved_map = {int(r["question_id"]): dict(r) for r in saved_rows}

    questions = []
    for q in q_rows:
        qid = int(q["id"])
        saved = saved_map.get(qid, {})
        item = {
            "id": qid,
            "question_text": q["question_text"],
            "option_a": q["option_a"],
            "option_b": q["option_b"],
            "option_c": q["option_c"],
            "option_d": q["option_d"],
            "marks": float(q["marks"]),
            "selected_option": saved.get("selected_option"),
        }
        if include_answers_key:
            item["correct_option"] = q["correct_option"]
            item["explanation"] = q["explanation"]
            item["is_correct"] = bool(saved.get("is_correct", 0))
        questions.append(item)

    now = datetime.now(timezone.utc)
    expires_at = parse_iso_utc(attempt["expires_at"])
    remaining_seconds = max(0, int((expires_at - now).total_seconds())) if attempt["status"] == "in_progress" else 0

    return {
        "attempt": attempt,
        "assessment": {
            "id": int(assessment["id"]),
            "title": assessment["title"],
            "type": assessment["type"],
            "time_limit_minutes": int(assessment["time_limit_minutes"]),
            "negative_marking": float(assessment["negative_marking"]),
        },
        "remaining_seconds": remaining_seconds,
        "questions": questions,
    }


@router.post("/assessments/{assessment_id}/start")
def start_assessment(
    assessment_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Start or resume a timed quiz or approved paid mock test."""
    sid = int(student["id"])
    assessment = conn.execute(
        "SELECT * FROM assessments WHERE id = ? AND is_published = 1",
        (assessment_id,),
    ).fetchone()
    if not assessment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    if not student_can_access(conn, sid, assessment["target_all"], "assessment_groups", "assessment_id", assessment_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not available for your batch group.")

    q_count = conn.execute("SELECT COUNT(*) FROM questions WHERE assessment_id = ?", (assessment_id,)).fetchone()[0]
    if q_count == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This test has no questions yet.")

    # Enforce payment approval for Paid Mock Tests
    if assessment["type"] == "mock_test" and int(assessment["price_inr"]) > 0:
        approved = conn.execute(
            "SELECT id FROM mock_payments WHERE student_id = ? AND assessment_id = ? AND status = 'approved' LIMIT 1",
            (sid, assessment_id),
        ).fetchone()
        if not approved:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Payment approval required before taking this mock test.",
            )

    # Check existing in-progress attempt first (resumes remaining server time!)
    open_row = conn.execute(
        "SELECT * FROM attempts WHERE student_id = ? AND assessment_id = ? AND status = 'in_progress' ORDER BY id DESC LIMIT 1",
        (sid, assessment_id),
    ).fetchone()
    if open_row:
        checked = _auto_close_if_expired(conn, open_row)
        if checked["status"] == "in_progress":
            return _build_attempt_payload(conn, checked, include_answers_key=False)

    # For free quizzes where retakes are disabled, block if already completed
    if assessment["type"] == "quiz" and int(assessment["allow_retakes"]) == 0:
        done = conn.execute(
            "SELECT id FROM attempts WHERE student_id = ? AND assessment_id = ? AND status != 'in_progress' LIMIT 1",
            (sid, assessment_id),
        ).fetchone()
        if done:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only 1 attempt is allowed for this quiz.")

    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=int(assessment["time_limit_minutes"]))
    try:
        cur = conn.execute(
            """INSERT INTO attempts (student_id, assessment_id, started_at, expires_at, status)
               VALUES (?, ?, ?, ?, 'in_progress')""",
            (sid, assessment_id, now.isoformat(), expires.isoformat()),
        )
        conn.commit()
        new_attempt = dict(conn.execute("SELECT * FROM attempts WHERE id = ?", (cur.lastrowid,)).fetchone())
    except Exception as exc:
        conn.rollback()
        if "IntegrityError" in type(exc).__name__ or "UniqueViolation" in type(exc).__name__:
            existing = conn.execute(
                "SELECT * FROM attempts WHERE student_id = ? AND assessment_id = ? AND status = 'in_progress' ORDER BY id DESC LIMIT 1",
                (sid, assessment_id),
            ).fetchone()
            if existing:
                return _build_attempt_payload(conn, dict(existing), include_answers_key=False)
        raise
    return _build_attempt_payload(conn, new_attempt, include_answers_key=False)


@router.post("/attempts/{attempt_id}/save")
def save_attempt_progress(
    attempt_id: int,
    payload: SaveAnswersRequest,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Persist in-progress answers while server timer is still active."""
    row = conn.execute("SELECT * FROM attempts WHERE id = ? AND student_id = ?", (attempt_id, student["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found.")
    checked = _auto_close_if_expired(conn, row)
    if checked["status"] != "in_progress":
        return {"status": checked["status"], "message": "Time expired; attempt auto-submitted."}

    valid_qids = {
        int(r["id"])
        for r in conn.execute("SELECT id FROM questions WHERE assessment_id = ?", (row["assessment_id"],)).fetchall()
    }
    for qid, opt in payload.answers.items():
        if int(qid) not in valid_qids:
            continue
        clean_opt = opt.upper() if opt and opt.upper() in ("A", "B", "C", "D") else None
        conn.execute(
            """INSERT INTO attempt_answers (attempt_id, question_id, selected_option, is_correct)
               VALUES (?, ?, ?, 0)
               ON CONFLICT(attempt_id, question_id)
               DO UPDATE SET selected_option = excluded.selected_option""",
            (attempt_id, int(qid), clean_opt),
        )
    conn.commit()
    return {"status": "in_progress"}


@router.post("/attempts/{attempt_id}/submit")
def submit_attempt(
    attempt_id: int,
    payload: SaveAnswersRequest,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Submit and grade a timed quiz or mock test, enforcing server deadline."""
    row = conn.execute("SELECT * FROM attempts WHERE id = ? AND student_id = ?", (attempt_id, student["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found.")
    if row["status"] != "in_progress":
        return _build_attempt_payload(conn, dict(row), include_answers_key=True)

    now = datetime.now(timezone.utc)
    expires_at = parse_iso_utc(row["expires_at"])
    is_past_grace = now > expires_at + timedelta(seconds=SUBMIT_GRACE_SECONDS)
    # If student submitted wildly past deadline, ignore new answers and grade saved progress
    finalized = finalize_attempt(
        conn,
        attempt_id,
        answers_map=None if is_past_grace else payload.answers,
        timed_out=now > expires_at,
    )
    return _build_attempt_payload(conn, finalized, include_answers_key=True)


@router.get("/attempts/{attempt_id}")
def get_attempt(
    attempt_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Fetch in-progress attempt (no answer key) or completed scorecard (with answer key)."""
    row = conn.execute("SELECT * FROM attempts WHERE id = ? AND student_id = ?", (attempt_id, student["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found.")
    checked = _auto_close_if_expired(conn, row)
    include_key = checked["status"] != "in_progress"
    return _build_attempt_payload(conn, checked, include_answers_key=include_key)
