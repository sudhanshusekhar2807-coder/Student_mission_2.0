"""Student Portal endpoints: group-filtered notices/materials, timed quizzes, and paid mock tests with QR unlock."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.ai_service import generate_doubt_hint, generate_question_hint
from app.auth import check_rate_limit_db, record_rate_limit_hit_db
from app.database import get_db, utc_now_iso
from app.deps import (
    ALLOWED_IMAGE_EXTS,
    ALLOWED_PAYMENT_IMAGE_EXTS,
    finalize_attempt,
    get_student_group_ids,
    log_audit_event,
    parse_iso_utc,
    require_student,
    save_upload_file,
    serve_stored_file,
    student_can_access,
)
from app.email_service import send_test_result_email

router = APIRouter(prefix="/api/student", tags=["student"], dependencies=[Depends(require_student)])

SUBMIT_GRACE_SECONDS = 10


class SaveAnswersRequest(BaseModel):
    answers: dict[int, Optional[str]] = Field(default_factory=dict)


class RevisionToggleRequest(BaseModel):
    bookmarked: Optional[bool] = None
    mastered: Optional[bool] = None


class PrivacyPreferencesRequest(BaseModel):
    show_on_leaderboard: bool


class PrivacyRequestCreate(BaseModel):
    request_type: str = Field(..., pattern="^(deletion|correction|grievance)$")
    details: str = Field(default="", max_length=1500)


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

    revision_wrong_count = _count_active_revision_items(conn, sid, group_ids)
    open_doubts_count = conn.execute(
        """SELECT COUNT(*) FROM doubts d
           WHERE d.status = 'open' AND (d.student_id = ? OR d.group_id IS NULL"""
        + (f" OR d.group_id IN ({','.join('?' for _ in group_ids)})" if group_ids else "")
        + ")",
        [sid, *group_ids],
    ).fetchone()[0]
    lb_row = conn.execute("SELECT show_on_leaderboard FROM users WHERE id = ?", (sid,)).fetchone()
    show_on_lb = bool(lb_row["show_on_leaderboard"]) if lb_row else True

    return {
        "student": {**student, "groups": groups, "show_on_leaderboard": show_on_lb},
        "notices": notices,
        "materials": materials,
        "quizzes": quizzes,
        "mock_tests": mock_tests,
        "revision_count": int(revision_wrong_count),
        "open_doubts_count": int(open_doubts_count),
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
    payload_out = _build_attempt_payload(conn, finalized, include_answers_key=True)
    try:
        send_test_result_email(
            student["email"],
            student["name"],
            payload_out["assessment"]["title"],
            float(finalized["score"]),
            float(finalized["total_marks"]),
            int(finalized["correct_count"]),
            int(finalized["wrong_count"]),
            int(finalized["unanswered_count"]),
        )
    except Exception:
        pass
    return payload_out


def _attempt_duration_seconds(attempt: dict) -> int:
    try:
        if not attempt.get("submitted_at") or not attempt.get("started_at"):
            return 0
        delta = (parse_iso_utc(attempt["submitted_at"]) - parse_iso_utc(attempt["started_at"])).total_seconds()
        return max(0, int(round(delta)))
    except Exception:
        return 0


def _compute_assessment_rankings(conn: sqlite3.Connection, assessment_id: int) -> list[dict]:
    """Rank students by their best finalized score on an assessment (tie-break earlier submission)."""
    rows = conn.execute(
        """SELECT atp.id, atp.student_id, atp.score, atp.total_marks, atp.correct_count,
                  atp.wrong_count, atp.unanswered_count, atp.started_at, atp.submitted_at,
                  u.name AS student_name, u.show_on_leaderboard
           FROM attempts atp
           JOIN users u ON u.id = atp.student_id
           WHERE atp.assessment_id = ? AND atp.status != 'in_progress'
           ORDER BY atp.score DESC, atp.submitted_at ASC, atp.id ASC""",
        (assessment_id,),
    ).fetchall()
    best_by_student: dict[int, dict] = {}
    for r in rows:
        sid = int(r["student_id"])
        if sid not in best_by_student:
            d = dict(r)
            d["duration_seconds"] = _attempt_duration_seconds(d)
            best_by_student[sid] = d
    ranked = sorted(
        best_by_student.values(),
        key=lambda x: (-float(x["score"]), x.get("submitted_at") or "", int(x["id"])),
    )
    total = len(ranked)
    for idx, entry in enumerate(ranked, start=1):
        entry["rank"] = idx
        entry["total_participants"] = total
        if total <= 1:
            entry["percentile"] = 100.0
        else:
            ahead_or_tied_below = total - idx
            entry["percentile"] = round((ahead_or_tied_below / (total - 1)) * 100, 1)
    return ranked


def _count_active_revision_items(conn: sqlite3.Connection, student_id: int, group_ids: list[int]) -> int:
    a_clause, a_params = _group_filter_clause(group_ids, "assessment_groups", "assessment_id", "a")
    wrong_rows = conn.execute(
        f"""SELECT DISTINCT aa.question_id
            FROM attempt_answers aa
            JOIN attempts atp ON atp.id = aa.attempt_id
            JOIN assessments a ON a.id = atp.assessment_id
            WHERE atp.student_id = ? AND atp.status != 'in_progress'
              AND aa.is_correct = 0 AND aa.selected_option IS NOT NULL
              AND {a_clause}""",
        [student_id, *a_params],
    ).fetchall()
    bm_rows = conn.execute(
        "SELECT question_id, bookmarked, mastered FROM revision_bookmarks WHERE student_id = ?",
        (student_id,),
    ).fetchall()
    bm_map = {int(r["question_id"]): (bool(r["bookmarked"]), bool(r["mastered"])) for r in bm_rows}
    wrong_ids = {int(r["question_id"]) for r in wrong_rows}
    active = 0
    for qid in wrong_ids:
        _bm, mastered = bm_map.get(qid, (False, False))
        if not mastered:
            active += 1
    return active


def _student_can_access_doubt(conn: sqlite3.Connection, student_id: int, doubt_row: sqlite3.Row) -> bool:
    if int(doubt_row["student_id"]) == student_id:
        return True
    gid = doubt_row["group_id"]
    if gid is None:
        return True
    return int(gid) in get_student_group_ids(conn, student_id)


@router.get("/attempts/{attempt_id}")
def get_attempt(
    attempt_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Fetch in-progress attempt (no answer key) or completed scorecard (with answer key & rank)."""
    row = conn.execute("SELECT * FROM attempts WHERE id = ? AND student_id = ?", (attempt_id, student["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found.")
    checked = _auto_close_if_expired(conn, row)
    include_key = checked["status"] != "in_progress"
    payload = _build_attempt_payload(conn, checked, include_answers_key=include_key)
    if include_key:
        sid = int(student["id"])
        ranked = _compute_assessment_rankings(conn, int(checked["assessment_id"]))
        my_entry = next((e for e in ranked if int(e["student_id"]) == sid), None)
        payload["rank"] = my_entry["rank"] if my_entry else None
        payload["total_participants"] = len(ranked)
        payload["percentile"] = my_entry["percentile"] if my_entry else None
        payload["duration_seconds"] = _attempt_duration_seconds(checked)
        payload["student_name"] = student["name"]
        payload["student_email"] = student["email"]
        bm_rows = conn.execute(
            "SELECT question_id, bookmarked, mastered FROM revision_bookmarks WHERE student_id = ?",
            (sid,),
        ).fetchall()
        payload["bookmarked_qids"] = [int(r["question_id"]) for r in bm_rows if r["bookmarked"]]
        payload["mastered_qids"] = [int(r["question_id"]) for r in bm_rows if r["mastered"]]
    return payload


@router.get("/analytics")
def student_analytics(
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Return student performance analytics, score trend, accuracy, and leaderboard-eligible assessments."""
    sid = int(student["id"])
    group_ids = get_student_group_ids(conn, sid)
    a_clause, a_params = _group_filter_clause(group_ids, "assessment_groups", "assessment_id", "a")

    attempt_rows = conn.execute(
        """SELECT atp.*, a.title AS assessment_title, a.type AS assessment_type, a.time_limit_minutes
           FROM attempts atp
           JOIN assessments a ON a.id = atp.assessment_id
           WHERE atp.student_id = ? AND atp.status != 'in_progress'
           ORDER BY atp.submitted_at ASC, atp.id ASC""",
        (sid,),
    ).fetchall()

    ranking_cache: dict[int, list[dict]] = {}
    trend: list[dict] = []
    total_correct = 0
    total_wrong = 0
    total_unanswered = 0
    total_duration = 0
    percentages: list[float] = []

    for r in attempt_rows:
        d = dict(r)
        aid = int(d["assessment_id"])
        if aid not in ranking_cache:
            ranking_cache[aid] = _compute_assessment_rankings(conn, aid)
        ranked = ranking_cache[aid]
        me = next((e for e in ranked if int(e["student_id"]) == sid), None)
        tm = float(d["total_marks"] or 0.0)
        sc = float(d["score"] or 0.0)
        pct = round((sc / tm) * 100, 1) if tm > 0 else 0.0
        dur = _attempt_duration_seconds(d)
        percentages.append(pct)
        total_correct += int(d["correct_count"] or 0)
        total_wrong += int(d["wrong_count"] or 0)
        total_unanswered += int(d["unanswered_count"] or 0)
        total_duration += dur
        trend.append(
            {
                "attempt_id": int(d["id"]),
                "assessment_id": aid,
                "title": d["assessment_title"],
                "type": d["assessment_type"],
                "score": sc,
                "total_marks": tm,
                "percentage": pct,
                "correct_count": int(d["correct_count"] or 0),
                "wrong_count": int(d["wrong_count"] or 0),
                "unanswered_count": int(d["unanswered_count"] or 0),
                "duration_seconds": dur,
                "submitted_at": d["submitted_at"],
                "rank": me["rank"] if me else None,
                "total_participants": len(ranked),
                "percentile": me["percentile"] if me else None,
            }
        )

    attempted_qs = total_correct + total_wrong
    accuracy_pct = round((total_correct / attempted_qs) * 100, 1) if attempted_qs > 0 else 0.0
    tests_taken = len(trend)
    avg_pct = round(sum(percentages) / tests_taken, 1) if tests_taken > 0 else 0.0
    best_pct = max(percentages) if percentages else 0.0
    avg_time_min = round((total_duration / tests_taken) / 60, 1) if tests_taken > 0 else 0.0

    lb_assessments = [
        dict(r)
        for r in conn.execute(
            f"""SELECT a.id, a.title, a.type,
                       (SELECT COUNT(DISTINCT atp.student_id) FROM attempts atp
                        WHERE atp.assessment_id = a.id AND atp.status != 'in_progress') AS participants
                FROM assessments a
                WHERE a.is_published = 1 AND {a_clause}
                ORDER BY a.id DESC""",
            a_params,
        ).fetchall()
    ]
    user_lb = conn.execute("SELECT show_on_leaderboard FROM users WHERE id = ?", (sid,)).fetchone()
    return {
        "summary": {
            "tests_taken": tests_taken,
            "avg_percentage": avg_pct,
            "best_percentage": best_pct,
            "accuracy_pct": accuracy_pct,
            "total_correct": total_correct,
            "total_wrong": total_wrong,
            "total_unanswered": total_unanswered,
            "avg_time_minutes": avg_time_min,
            "show_on_leaderboard": bool(user_lb["show_on_leaderboard"]) if user_lb else True,
        },
        "trend": trend,
        "assessments": lb_assessments,
    }


@router.get("/assessments/{assessment_id}/leaderboard")
def student_assessment_leaderboard(
    assessment_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Return privacy-respecting batch leaderboard for an assessment the student can access."""
    sid = int(student["id"])
    assessment = conn.execute(
        "SELECT id, title, type, target_all, is_published FROM assessments WHERE id = ? AND is_published = 1",
        (assessment_id,),
    ).fetchone()
    if not assessment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment not found.")
    if not student_can_access(conn, sid, assessment["target_all"], "assessment_groups", "assessment_id", assessment_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this assessment.")

    ranked = _compute_assessment_rankings(conn, assessment_id)
    my_entry = next((e for e in ranked if int(e["student_id"]) == sid), None)
    entries = []
    for e in ranked[:50]:
        is_me = int(e["student_id"]) == sid
        visible_name = e["student_name"] if (is_me or int(e["show_on_leaderboard"] or 0) == 1) else "Anonymous Learner"
        tm = float(e["total_marks"] or 0.0)
        sc = float(e["score"] or 0.0)
        entries.append(
            {
                "rank": e["rank"],
                "display_name": visible_name,
                "is_me": is_me,
                "score": sc,
                "total_marks": tm,
                "percentage": round((sc / tm) * 100, 1) if tm > 0 else 0.0,
                "percentile": e["percentile"],
                "duration_seconds": e["duration_seconds"],
                "submitted_at": e["submitted_at"],
            }
        )
    return {
        "assessment": {"id": int(assessment["id"]), "title": assessment["title"], "type": assessment["type"]},
        "total_participants": len(ranked),
        "my_rank": my_entry["rank"] if my_entry else None,
        "my_percentile": my_entry["percentile"] if my_entry else None,
        "entries": entries,
    }


@router.get("/revision-bank")
def get_revision_bank(
    filter: str = "wrong",
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Return wrong-answer revision bank and manually bookmarked questions for the student."""
    sid = int(student["id"])
    group_ids = get_student_group_ids(conn, sid)
    a_clause, a_params = _group_filter_clause(group_ids, "assessment_groups", "assessment_id", "a")

    wrong_rows = conn.execute(
        f"""SELECT q.id AS question_id, q.assessment_id, q.question_text,
                   q.option_a, q.option_b, q.option_c, q.option_d,
                   q.correct_option, q.explanation, q.ai_hint, q.marks,
                   a.title AS assessment_title, a.type AS assessment_type,
                   aa.selected_option, atp.submitted_at
            FROM attempt_answers aa
            JOIN attempts atp ON atp.id = aa.attempt_id
            JOIN questions q ON q.id = aa.question_id
            JOIN assessments a ON a.id = q.assessment_id
            WHERE atp.student_id = ? AND atp.status != 'in_progress'
              AND aa.is_correct = 0 AND aa.selected_option IS NOT NULL
              AND {a_clause}
            ORDER BY atp.submitted_at DESC, atp.id DESC""",
        [sid, *a_params],
    ).fetchall()

    bm_rows = conn.execute(
        f"""SELECT rb.question_id, rb.bookmarked, rb.mastered, rb.updated_at,
                   q.assessment_id, q.question_text, q.option_a, q.option_b, q.option_c, q.option_d,
                   q.correct_option, q.explanation, q.ai_hint, q.marks,
                   a.title AS assessment_title, a.type AS assessment_type
            FROM revision_bookmarks rb
            JOIN questions q ON q.id = rb.question_id
            JOIN assessments a ON a.id = q.assessment_id
            WHERE rb.student_id = ? AND {a_clause}""",
        [sid, *a_params],
    ).fetchall()

    bm_map: dict[int, dict] = {int(r["question_id"]): dict(r) for r in bm_rows}
    items_map: dict[int, dict] = {}

    for wr in wrong_rows:
        qid = int(wr["question_id"])
        if qid not in items_map:
            bm = bm_map.get(qid, {})
            items_map[qid] = {
                "question_id": qid,
                "assessment_id": int(wr["assessment_id"]),
                "assessment_title": wr["assessment_title"],
                "assessment_type": wr["assessment_type"],
                "question_text": wr["question_text"],
                "option_a": wr["option_a"],
                "option_b": wr["option_b"],
                "option_c": wr["option_c"],
                "option_d": wr["option_d"],
                "correct_option": wr["correct_option"],
                "explanation": wr["explanation"],
                "ai_hint": wr["ai_hint"] or "",
                "marks": float(wr["marks"] or 1.0),
                "last_selected": wr["selected_option"],
                "wrong_count": 1,
                "is_wrong": True,
                "bookmarked": bool(bm.get("bookmarked", 0)),
                "mastered": bool(bm.get("mastered", 0)),
                "last_seen": wr["submitted_at"],
            }
        else:
            items_map[qid]["wrong_count"] += 1

    for qid, bm in bm_map.items():
        if qid not in items_map and bm.get("bookmarked"):
            items_map[qid] = {
                "question_id": qid,
                "assessment_id": int(bm["assessment_id"]),
                "assessment_title": bm["assessment_title"],
                "assessment_type": bm["assessment_type"],
                "question_text": bm["question_text"],
                "option_a": bm["option_a"],
                "option_b": bm["option_b"],
                "option_c": bm["option_c"],
                "option_d": bm["option_d"],
                "correct_option": bm["correct_option"],
                "explanation": bm["explanation"],
                "ai_hint": bm["ai_hint"] or "",
                "marks": float(bm["marks"] or 1.0),
                "last_selected": None,
                "wrong_count": 0,
                "is_wrong": False,
                "bookmarked": True,
                "mastered": bool(bm.get("mastered", 0)),
                "last_seen": bm["updated_at"],
            }

    all_items = list(items_map.values())
    counts = {
        "wrong": sum(1 for x in all_items if x["is_wrong"] and not x["mastered"]),
        "bookmarked": sum(1 for x in all_items if x["bookmarked"]),
        "mastered": sum(1 for x in all_items if x["mastered"]),
        "all": len(all_items),
    }
    mode = filter if filter in ("wrong", "bookmarked", "mastered", "all") else "wrong"
    if mode == "wrong":
        filtered = [x for x in all_items if x["is_wrong"] and not x["mastered"]]
    elif mode == "bookmarked":
        filtered = [x for x in all_items if x["bookmarked"]]
    elif mode == "mastered":
        filtered = [x for x in all_items if x["mastered"]]
    else:
        filtered = all_items
    return {"counts": counts, "items": filtered}


@router.post("/questions/{question_id}/revision")
def update_question_revision(
    question_id: int,
    payload: RevisionToggleRequest,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Bookmark a question or mark a wrong answer as mastered."""
    sid = int(student["id"])
    q_row = conn.execute(
        """SELECT q.id, a.target_all, a.id AS assessment_id
           FROM questions q JOIN assessments a ON a.id = q.assessment_id
           WHERE q.id = ? AND a.is_published = 1""",
        (question_id,),
    ).fetchone()
    if not q_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found.")
    if not student_can_access(conn, sid, q_row["target_all"], "assessment_groups", "assessment_id", int(q_row["assessment_id"])):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Question not accessible for your group.")

    existing = conn.execute(
        "SELECT bookmarked, mastered FROM revision_bookmarks WHERE student_id = ? AND question_id = ?",
        (sid, question_id),
    ).fetchone()
    cur_bm = bool(existing["bookmarked"]) if existing else False
    cur_m = bool(existing["mastered"]) if existing else False
    new_bm = cur_bm if payload.bookmarked is None else bool(payload.bookmarked)
    new_m = cur_m if payload.mastered is None else bool(payload.mastered)

    conn.execute(
        """INSERT INTO revision_bookmarks (student_id, question_id, bookmarked, mastered, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(student_id, question_id)
           DO UPDATE SET bookmarked = excluded.bookmarked, mastered = excluded.mastered, updated_at = excluded.updated_at""",
        (sid, question_id, 1 if new_bm else 0, 1 if new_m else 0, utc_now_iso()),
    )
    conn.commit()
    return {"question_id": question_id, "bookmarked": new_bm, "mastered": new_m}


@router.post("/questions/{question_id}/ai-hint")
def get_question_ai_hint(
    question_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Generate (or return cached) AI Tutor step-by-step hint for an already-attempted MCQ."""
    sid = int(student["id"])
    q_row = conn.execute(
        """SELECT q.*, a.target_all, a.id AS a_id
           FROM questions q JOIN assessments a ON a.id = q.assessment_id
           WHERE q.id = ? AND a.is_published = 1""",
        (question_id,),
    ).fetchone()
    if not q_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found.")
    if not student_can_access(conn, sid, q_row["target_all"], "assessment_groups", "assessment_id", int(q_row["a_id"])):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Question not accessible for your group.")

    # Prevent live-exam cheating: only allow AI hints after student has submitted this assessment
    attempted = conn.execute(
        "SELECT id FROM attempts WHERE student_id = ? AND assessment_id = ? AND status != 'in_progress' LIMIT 1",
        (sid, int(q_row["a_id"])),
    ).fetchone()
    if not attempted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AI Hints unlock after you submit this quiz or mock test.",
        )

    cached = (q_row["ai_hint"] or "").strip()
    if cached:
        return {"question_id": question_id, "hint": cached, "cached": True}

    check_rate_limit_db(
        conn, f"ai_hint:stu:{sid}", max_attempts=15, window_seconds=3600,
        detail="Hourly AI hint limit reached (15/hr). Please try again later.",
    )
    check_rate_limit_db(
        conn, "ai_hint:global:day", max_attempts=200, window_seconds=86400,
        detail="Daily AI Tutor quota reached. Please try again tomorrow.",
    )
    hint = generate_question_hint(
        question_text=q_row["question_text"],
        option_a=q_row["option_a"],
        option_b=q_row["option_b"],
        option_c=q_row["option_c"],
        option_d=q_row["option_d"],
        correct_option=q_row["correct_option"],
        explanation=q_row["explanation"] or "",
    )
    conn.execute("UPDATE questions SET ai_hint = ? WHERE id = ?", (hint, question_id))
    record_rate_limit_hit_db(conn, f"ai_hint:stu:{sid}", window_seconds=3600)
    record_rate_limit_hit_db(conn, "ai_hint:global:day", window_seconds=86400)
    return {"question_id": question_id, "hint": hint, "cached": False}


@router.post("/doubts/{doubt_id}/ai-hint")
def get_doubt_ai_hint(
    doubt_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Generate (or return cached) AI Tutor guided hint for a student doubt."""
    sid = int(student["id"])
    row = conn.execute("SELECT * FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    if not _student_can_access_doubt(conn, sid, row):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this doubt.")

    cached = (row["ai_hint"] or "").strip()
    if cached:
        return {"doubt_id": doubt_id, "hint": cached, "cached": True}

    check_rate_limit_db(
        conn, f"ai_hint:stu:{sid}", max_attempts=15, window_seconds=3600,
        detail="Hourly AI hint limit reached (15/hr). Please try again later.",
    )
    check_rate_limit_db(
        conn, "ai_hint:global:day", max_attempts=200, window_seconds=86400,
        detail="Daily AI Tutor quota reached. Please try again tomorrow.",
    )
    hint = generate_doubt_hint(subject=row["subject"], title=row["title"], body=row["body"])
    conn.execute("UPDATE doubts SET ai_hint = ? WHERE id = ?", (hint, doubt_id))
    record_rate_limit_hit_db(conn, f"ai_hint:stu:{sid}", window_seconds=3600)
    record_rate_limit_hit_db(conn, "ai_hint:global:day", window_seconds=86400)
    return {"doubt_id": doubt_id, "hint": hint, "cached": False}


def _serialize_doubts(conn: sqlite3.Connection, doubt_rows: list) -> list[dict]:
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
def list_student_doubts(
    status_filter: Optional[str] = None,
    q: str = "",
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """List doubts visible to the student (their own, general, or their batch groups)."""
    sid = int(student["id"])
    group_ids = get_student_group_ids(conn, sid)
    where_parts = [
        "(d.student_id = ? OR d.group_id IS NULL"
        + (f" OR d.group_id IN ({','.join('?' for _ in group_ids)})" if group_ids else "")
        + ")"
    ]
    params: list = [sid, *group_ids]
    if status_filter in ("open", "resolved"):
        where_parts.append("d.status = ?")
        params.append(status_filter)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        where_parts.append("(LOWER(d.title) LIKE ? OR LOWER(d.body) LIKE ? OR LOWER(d.subject) LIKE ?)")
        params.extend([like, like, like])

    rows = conn.execute(
        f"""SELECT d.*, u.name AS student_name, g.name AS group_name
            FROM doubts d
            JOIN users u ON u.id = d.student_id
            LEFT JOIN groups g ON g.id = d.group_id
            WHERE {' AND '.join(where_parts)}
            ORDER BY CASE d.status WHEN 'open' THEN 0 ELSE 1 END, d.updated_at DESC, d.id DESC
            LIMIT 100""",
        params,
    ).fetchall()
    return {"doubts": _serialize_doubts(conn, rows)}


@router.post("/doubts", status_code=status.HTTP_201_CREATED)
async def create_student_doubt(
    title: str = Form(...),
    subject: str = Form(...),
    body: str = Form(...),
    group_id: str = Form(""),
    image: Optional[UploadFile] = File(default=None),
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Post a new batch-scoped doubt with optional photo."""
    sid = int(student["id"])
    clean_title = title.strip()
    clean_subject = subject.strip()
    clean_body = body.strip()
    if len(clean_title) < 3 or len(clean_title) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Title must be 3 to 160 characters.")
    if len(clean_subject) < 2 or len(clean_subject) > 80:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Subject must be 2 to 80 characters.")
    if len(clean_body) < 5 or len(clean_body) > 3000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Describe your doubt in 5 to 3000 characters.")

    parsed_gid: Optional[int] = None
    if group_id.strip():
        if not group_id.strip().isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid batch group selected.")
        parsed_gid = int(group_id.strip())
        if parsed_gid not in get_student_group_ids(conn, sid):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only post doubts to your assigned batch.")

    img_path = ""
    if image and image.filename:
        img_path, _ = await save_upload_file(image, "doubts", ALLOWED_IMAGE_EXTS)

    now = utc_now_iso()
    cur = conn.execute(
        """INSERT INTO doubts (student_id, group_id, subject, title, body, image_path, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)""",
        (sid, parsed_gid, clean_subject, clean_title, clean_body, img_path, now, now),
    )
    conn.commit()
    return {"id": cur.lastrowid, "message": "Doubt posted! Faculty will reply shortly."}


@router.post("/doubts/{doubt_id}/reply", status_code=status.HTTP_201_CREATED)
async def reply_student_doubt(
    doubt_id: int,
    body: str = Form(...),
    image: Optional[UploadFile] = File(default=None),
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Reply to a doubt visible to the student."""
    sid = int(student["id"])
    row = conn.execute("SELECT * FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    if not _student_can_access_doubt(conn, sid, row):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this doubt.")
    clean_body = body.strip()
    if len(clean_body) < 2 or len(clean_body) > 2500:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Reply must be 2 to 2500 characters.")

    img_path = ""
    if image and image.filename:
        img_path, _ = await save_upload_file(image, "doubts", ALLOWED_IMAGE_EXTS)

    now = utc_now_iso()
    cur = conn.execute(
        """INSERT INTO doubt_replies (doubt_id, author_id, author_role, body, image_path, created_at)
           VALUES (?, ?, 'student', ?, ?, ?)""",
        (doubt_id, sid, clean_body, img_path, now),
    )
    conn.execute("UPDATE doubts SET updated_at = ? WHERE id = ?", (now, doubt_id))
    conn.commit()
    return {"id": cur.lastrowid, "message": "Reply added!"}


@router.patch("/doubts/{doubt_id}/resolve")
def resolve_own_doubt(
    doubt_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Allow the doubt author to mark their own doubt as resolved."""
    sid = int(student["id"])
    row = conn.execute("SELECT id, student_id FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doubt not found.")
    if int(row["student_id"]) != sid:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the student who posted this doubt can resolve it.")
    conn.execute("UPDATE doubts SET status = 'resolved', updated_at = ? WHERE id = ?", (utc_now_iso(), doubt_id))
    conn.commit()
    return {"message": "Doubt marked as resolved."}


@router.get("/doubts/{doubt_id}/image")
def get_student_doubt_image(
    doubt_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    row = conn.execute("SELECT student_id, group_id, image_path FROM doubts WHERE id = ?", (doubt_id,)).fetchone()
    if not row or not row["image_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
    if not _student_can_access_doubt(conn, int(student["id"]), row):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return serve_stored_file(row["image_path"])


@router.get("/doubt-replies/{reply_id}/image")
def get_student_reply_image(
    reply_id: int,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    row = conn.execute(
        """SELECT dr.image_path, d.student_id, d.group_id
           FROM doubt_replies dr JOIN doubts d ON d.id = dr.doubt_id
           WHERE dr.id = ?""",
        (reply_id,),
    ).fetchone()
    if not row or not row["image_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
    if not _student_can_access_doubt(conn, int(student["id"]), row):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return serve_stored_file(row["image_path"])


@router.patch("/privacy/preferences")
def update_privacy_preferences(
    payload: PrivacyPreferencesRequest,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Update student's leaderboard privacy preference."""
    conn.execute(
        "UPDATE users SET show_on_leaderboard = ? WHERE id = ?",
        (1 if payload.show_on_leaderboard else 0, student["id"]),
    )
    conn.commit()
    return {
        "show_on_leaderboard": payload.show_on_leaderboard,
        "message": (
            "Your name will appear on batch leaderboards."
            if payload.show_on_leaderboard
            else "You will appear as 'Anonymous Learner' on batch leaderboards."
        ),
    }


@router.get("/privacy/export")
def export_my_data(
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    """DPDP Act self-service export of the student's personal data as JSON."""
    sid = int(student["id"])
    profile_row = conn.execute(
        """SELECT id, name, email, phone, role, is_active, consent_accepted, consent_at,
                  consent_version, is_minor_guardian_consent, show_on_leaderboard, created_at
           FROM users WHERE id = ?""",
        (sid,),
    ).fetchone()
    groups = [
        dict(r)
        for r in conn.execute(
            """SELECT g.id, g.name, g.description FROM groups g
               JOIN student_groups sg ON sg.group_id = g.id WHERE sg.student_id = ?""",
            (sid,),
        ).fetchall()
    ]
    payments = [
        dict(r)
        for r in conn.execute(
            """SELECT mp.id, a.title AS mock_test, mp.amount_inr, mp.utr_number, mp.status,
                      mp.admin_note, mp.reviewed_at, mp.created_at
               FROM mock_payments mp JOIN assessments a ON a.id = mp.assessment_id
               WHERE mp.student_id = ? ORDER BY mp.id DESC""",
            (sid,),
        ).fetchall()
    ]
    attempts = [
        dict(r)
        for r in conn.execute(
            """SELECT atp.id, a.title AS assessment, a.type, atp.started_at, atp.submitted_at,
                      atp.score, atp.total_marks, atp.correct_count, atp.wrong_count,
                      atp.unanswered_count, atp.status
               FROM attempts atp JOIN assessments a ON a.id = atp.assessment_id
               WHERE atp.student_id = ? ORDER BY atp.id DESC""",
            (sid,),
        ).fetchall()
    ]
    bookmarks = [
        dict(r)
        for r in conn.execute(
            "SELECT question_id, bookmarked, mastered, updated_at FROM revision_bookmarks WHERE student_id = ?",
            (sid,),
        ).fetchall()
    ]
    doubts = [
        dict(r)
        for r in conn.execute(
            "SELECT id, subject, title, body, status, created_at, updated_at FROM doubts WHERE student_id = ? ORDER BY id DESC",
            (sid,),
        ).fetchall()
    ]
    replies = [
        dict(r)
        for r in conn.execute(
            "SELECT id, doubt_id, body, created_at FROM doubt_replies WHERE author_id = ? AND author_role = 'student' ORDER BY id DESC",
            (sid,),
        ).fetchall()
    ]
    privacy_reqs = [
        dict(r)
        for r in conn.execute(
            "SELECT id, request_type, details, status, admin_note, resolved_at, created_at FROM privacy_requests WHERE student_id = ? ORDER BY id DESC",
            (sid,),
        ).fetchall()
    ]
    bundle = {
        "exported_at": utc_now_iso(),
        "policy": "Digital Personal Data Protection Act, 2023 (India)",
        "profile": dict(profile_row) if profile_row else {},
        "assigned_groups": groups,
        "mock_payments": payments,
        "attempts": attempts,
        "revision_bookmarks": bookmarks,
        "doubts": doubts,
        "doubt_replies": replies,
        "privacy_requests": privacy_reqs,
    }
    log_audit_event(conn, sid, "dpdp_data_export", "student", sid)
    conn.commit()
    return Response(
        content=json.dumps(bundle, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="student-mission-my-data.json"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/privacy/requests")
def list_my_privacy_requests(
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """List the student's submitted DPDP privacy/deletion requests."""
    rows = conn.execute(
        """SELECT id, request_type, details, status, admin_note, resolved_at, created_at
           FROM privacy_requests WHERE student_id = ? ORDER BY id DESC""",
        (student["id"],),
    ).fetchall()
    return {"requests": [dict(r) for r in rows]}


@router.post("/privacy/requests", status_code=status.HTTP_201_CREATED)
def submit_privacy_request(
    payload: PrivacyRequestCreate,
    student: dict = Depends(require_student),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Submit a DPDP Act deletion, correction, or grievance request."""
    sid = int(student["id"])
    clean_details = payload.details.strip()
    if payload.request_type in ("correction", "grievance") and len(clean_details) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide at least a short description of your request (5+ chars).",
        )
    pending_same = conn.execute(
        "SELECT id FROM privacy_requests WHERE student_id = ? AND request_type = ? AND status IN ('pending', 'in_review')",
        (sid, payload.request_type),
    ).fetchone()
    if pending_same:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You already have an active {payload.request_type} request pending review.",
        )
    cur = conn.execute(
        """INSERT INTO privacy_requests (student_id, request_type, details, status, created_at)
           VALUES (?, ?, ?, 'pending', ?)""",
        (sid, payload.request_type, clean_details, utc_now_iso()),
    )
    log_audit_event(conn, sid, f"dpdp_request_{payload.request_type}", "privacy_request", cur.lastrowid)
    conn.commit()
    return {
        "id": cur.lastrowid,
        "message": "Your privacy request has been submitted to the Grievance Officer / Admin.",
    }
