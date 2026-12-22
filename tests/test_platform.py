"""End-to-end API tests for Student Mission 2.0 platform."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_sm.db"
    upload_dir = tmp_path / "uploads"
    monkeypatch.setenv("SM_DB_PATH", str(db_file))
    monkeypatch.setenv("SM_UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("SM_SECRET_KEY", "test-secret-key-for-pytest")

    from app.main import app

    with TestClient(app) as tc:
        yield tc


def _login(tc: TestClient, email: str, password: str) -> None:
    res = tc.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text


def test_public_overview_has_no_crash_course_or_11_12(client: TestClient) -> None:
    res = client.get("/api/public/overview")
    assert res.status_code == 200
    data = res.json()
    serialized = str(data["courses"]).lower()
    assert "crash" not in serialized
    assert "11th" not in serialized
    assert "12th" not in serialized

    enq = client.post(
        "/api/public/enquiries",
        json={
            "name": "Test Parent",
            "phone": "9876543210",
            "target_program": "Foundation Mastery (Classes 6th–8th)",
            "mode": "Offline",
            "message": "Need batch timings",
        },
    )
    assert enq.status_code == 201


def test_group_targeted_notices_and_materials(client: TestClient) -> None:
    # Seeded: student@studentmission.in is in Group 1 (Foundation), priya@studentmission.in is in Group 2 (Competitive)
    _login(client, "admin@studentmission.in", "Admin@123")

    # Publish group-1-only notice
    n_res = client.post(
        "/api/admin/notices",
        json={
            "title": "Group 1 Only Notice",
            "body": "Secret Group 1 update",
            "priority": "urgent",
            "target_all": False,
            "group_ids": [1],
        },
    )
    assert n_res.status_code == 201

    # Publish group-1-only study material
    m_res = client.post(
        "/api/admin/materials",
        data={
            "title": "Group 1 Math Notes",
            "subject": "Math",
            "description": "Group 1 PDF",
            "target_all": "false",
            "group_ids": "[1]",
            "external_url": "",
        },
        files={"file": ("group1.txt", b"Group 1 secret notes", "text/plain")},
    )
    assert m_res.status_code == 201
    mat_id = m_res.json()["id"]

    # Student 1 (in Group 1) sees it and can download
    _login(client, "student@studentmission.in", "Student@123")
    d1 = client.get("/api/student/dashboard").json()
    assert any(n["title"] == "Group 1 Only Notice" for n in d1["notices"])
    assert any(m["id"] == mat_id for m in d1["materials"])
    dl1 = client.get(f"/api/student/materials/{mat_id}/download")
    assert dl1.status_code == 200
    assert b"Group 1 secret notes" in dl1.content

    # Student 2 (in Group 2) does NOT see it and is blocked from downloading
    _login(client, "priya@studentmission.in", "Student@123")
    d2 = client.get("/api/student/dashboard").json()
    assert not any(n["title"] == "Group 1 Only Notice" for n in d2["notices"])
    assert not any(m["id"] == mat_id for m in d2["materials"])
    dl2 = client.get(f"/api/student/materials/{mat_id}/download")
    assert dl2.status_code == 403


def test_timed_quiz_scoring_and_server_deadline(client: TestClient) -> None:
    _login(client, "admin@studentmission.in", "Admin@123")
    q_res = client.post(
        "/api/admin/assessments",
        data={
            "title": "Timed Algebra Quiz",
            "description": "Quick algebra check",
            "type": "quiz",
            "time_limit_minutes": "5",
            "negative_marking": "0.5",
            "allow_retakes": "true",
            "target_all": "true",
            "is_published": "true",
            "questions_json": (
                '[{"question_text":"2+3=?","option_a":"4","option_b":"5","option_c":"6","option_d":"7",'
                '"correct_option":"B","marks":2,"explanation":"2+3=5"},'
                '{"question_text":"3*4=?","option_a":"10","option_b":"11","option_c":"12","option_d":"14",'
                '"correct_option":"C","marks":2,"explanation":"3*4=12"}]'
            ),
        },
    )
    assert q_res.status_code == 201
    quiz_id = q_res.json()["id"]

    _login(client, "student@studentmission.in", "Student@123")
    start = client.post(f"/api/student/assessments/{quiz_id}/start")
    assert start.status_code == 200
    payload = start.json()
    attempt_id = payload["attempt"]["id"]
    assert payload["remaining_seconds"] > 0
    # Ensure answer key is hidden while attempt is in progress
    assert "correct_option" not in payload["questions"][0]

    q1_id = payload["questions"][0]["id"]
    q2_id = payload["questions"][1]["id"]
    sub = client.post(
        f"/api/student/attempts/{attempt_id}/submit",
        json={"answers": {str(q1_id): "B", str(q2_id): "A"}},  # 1 right (+2), 1 wrong (-0.5) = 1.5
    )
    assert sub.status_code == 200
    graded = sub.json()
    assert graded["attempt"]["score"] == 1.5
    assert graded["attempt"]["correct_count"] == 1
    assert graded["attempt"]["wrong_count"] == 1

    # Now start a second attempt and simulate server timer expiry
    start2 = client.post(f"/api/student/assessments/{quiz_id}/start").json()
    att2_id = start2["attempt"]["id"]
    client.post(f"/api/student/attempts/{att2_id}/save", json={"answers": {str(q1_id): "B"}})

    from app.database import get_connection

    conn = get_connection()
    past = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    conn.execute("UPDATE attempts SET expires_at = ? WHERE id = ?", (past, att2_id))
    conn.commit()
    conn.close()

    # Checking attempt past deadline auto-finalizes with timed_out
    expired = client.get(f"/api/student/attempts/{att2_id}").json()
    assert expired["attempt"]["status"] == "timed_out"
    assert expired["attempt"]["score"] == 2.0


def test_paid_mock_test_qr_approval_and_unlimited_attempts(client: TestClient) -> None:
    _login(client, "admin@studentmission.in", "Admin@123")
    m_res = client.post(
        "/api/admin/assessments",
        data={
            "title": "Pro Paid Mock #99",
            "description": "Paid mock test with QR",
            "type": "mock_test",
            "time_limit_minutes": "10",
            "negative_marking": "0",
            "price_inr": "149",
            "upi_id": "sm2@upi",
            "target_all": "true",
            "is_published": "true",
            "questions_json": (
                '[{"question_text":"Capital of India?","option_a":"Mumbai","option_b":"New Delhi",'
                '"option_c":"Kolkata","option_d":"Chennai","correct_option":"B","marks":4,"explanation":"New Delhi"}]'
            ),
        },
        files={"qr_image": ("mock-qr.png", b"\x89PNG\r\n\x1a\nfakeqrdata", "image/png")},
    )
    assert m_res.status_code == 201
    mock_id = m_res.json()["id"]

    # Student cannot start before paying
    _login(client, "student@studentmission.in", "Student@123")
    blocked = client.post(f"/api/student/assessments/{mock_id}/start")
    assert blocked.status_code == 403

    # Student can fetch QR image
    qr_res = client.get(f"/api/student/mock-tests/{mock_id}/qr")
    assert qr_res.status_code == 200
    assert qr_res.content.startswith(b"\x89PNG")

    # Student submits UTR + screenshot
    pay_res = client.post(
        f"/api/student/mock-tests/{mock_id}/pay",
        data={"utr_number": "UTR9988776655"},
        files={"screenshot": ("pay.png", b"\x89PNG\r\n\x1a\nfakepay", "image/png")},
    )
    assert pay_res.status_code == 201
    payment_id = pay_res.json()["payment_id"]

    # Still blocked while pending
    assert client.post(f"/api/student/assessments/{mock_id}/start").status_code == 403

    # Duplicate UTR rejected for another student
    _login(client, "priya@studentmission.in", "Student@123")
    dup_res = client.post(
        f"/api/student/mock-tests/{mock_id}/pay",
        data={"utr_number": "UTR9988776655"},
        files={"screenshot": ("pay2.png", b"\x89PNG\r\n\x1a\nfakepay2", "image/png")},
    )
    assert dup_res.status_code == 409

    # Admin views screenshot & approves student 1 payment
    _login(client, "admin@studentmission.in", "Admin@123")
    shot_res = client.get(f"/api/admin/payments/{payment_id}/screenshot")
    assert shot_res.status_code == 200
    approve_res = client.post(
        f"/api/admin/payments/{payment_id}/review",
        json={"action": "approve", "admin_note": "Verified in bank statement"},
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"

    # Student 1 now takes the paid mock test MULTIPLE times (unlimited attempts!)
    _login(client, "student@studentmission.in", "Student@123")
    for expected_opt, expected_score in [("A", 0.0), ("B", 4.0)]:
        st = client.post(f"/api/student/assessments/{mock_id}/start")
        assert st.status_code == 200
        att = st.json()
        qid = att["questions"][0]["id"]
        sub = client.post(
            f"/api/student/attempts/{att['attempt']['id']}/submit",
            json={"answers": {str(qid): expected_opt}},
        )
        assert sub.status_code == 200
        assert sub.json()["attempt"]["score"] == expected_score


def test_admin_add_and_edit_batches_and_groups(client: TestClient) -> None:
    _login(client, "admin@studentmission.in", "Admin@123")

    # Admin adds a new batch with timing and matching student group
    create_res = client.post(
        "/api/admin/batches",
        json={
            "title": "Morning SSC Special Batch",
            "category": "Competitive",
            "target_audience": "SSC & Railway Aspirants",
            "duration": "8 Months",
            "mode": "Offline & Hybrid",
            "timing": "Morning: 6:30 AM – 8:30 AM",
            "highlights": ["Daily quant drills", "Weekly mock review"],
            "badge": "New Batch",
            "is_active": True,
            "create_student_group": True,
        },
    )
    assert create_res.status_code == 201
    batch_id = create_res.json()["batch"]["id"]

    # Confirm visible on public overview + matching student group created
    pub1 = client.get("/api/public/overview").json()
    match1 = next(c for c in pub1["courses"] if c["id"] == batch_id)
    assert match1["timing"] == "Morning: 6:30 AM – 8:30 AM"
    assert any(g["name"] == "Morning SSC Special Batch" for g in pub1["groups"])

    # Admin edits the batch timing, mode, and title
    edit_res = client.put(
        f"/api/admin/batches/{batch_id}",
        json={
            "title": "Evening SSC Target Batch",
            "category": "Competitive",
            "target_audience": "SSC CGL & CHSL",
            "duration": "9 Months",
            "mode": "Hybrid",
            "timing": "Evening: 5:00 PM – 7:00 PM",
            "highlights": ["Updated mock analysis"],
            "badge": "Updated",
            "is_active": True,
        },
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["batch"]["timing"] == "Evening: 5:00 PM – 7:00 PM"

    # Confirm public overview reflects edited timing & title
    pub2 = client.get("/api/public/overview").json()
    match2 = next(c for c in pub2["courses"] if c["id"] == batch_id)
    assert match2["title"] == "Evening SSC Target Batch"
    assert match2["timing"] == "Evening: 5:00 PM – 7:00 PM"
    assert match2["mode"] == "Hybrid"

    # Admin edits a student group
    grp_edit = client.put(
        "/api/admin/groups/1",
        json={"name": "Foundation Batch (6th-10th) Updated", "description": "4:00 PM - 6:00 PM"},
    )
    assert grp_edit.status_code == 200
    assert grp_edit.json()["group"]["name"] == "Foundation Batch (6th-10th) Updated"


def test_admin_teacher_bio_campus_mentors_and_track_records(client: TestClient) -> None:
    _login(client, "admin@studentmission.in", "Admin@123")

    # 1. Update solo educator bio, achievements, and photo
    bio_res = client.put(
        "/api/admin/teacher-profile",
        data={
            "teacher_name": "Vikram Aditya",
            "teacher_title": "Founder & Solo Mentor — Student Mission 2.0",
            "teacher_qualification": "M.Sc. Physics, B.Ed.",
            "teacher_experience": "11 Years Teaching",
            "teacher_bio": "Personally mentoring every learner with clear fundamentals.",
            "teacher_achievements_json": '["Top State Ranker Mentor", "700+ Selections"]',
        },
        files={"photo": ("teacher.png", b"\x89PNG\r\n\x1a\nfaketeacher", "image/png")},
    )
    assert bio_res.status_code == 200

    # 2. Update campus & helpline settings
    set_res = client.put(
        "/api/admin/settings",
        json={
            "institute_name": "Student Mission 2.0",
            "tagline": "Personal Mentorship & Timed Practice",
            "announcement_text": "Admissions Open for New Morning Batch!",
            "phone": "+91 99999 88888",
            "whatsapp": "919999988888",
            "email": "help@studentmission.in",
            "address": "Plot 42, Vidya Nagar, Near Central Library",
            "timings": "Mon – Sat: 6:30 AM – 8:00 PM",
        },
    )
    assert set_res.status_code == 200

    # 3. Add and edit mentor card
    m_add = client.post(
        "/api/admin/mentors",
        json={
            "name": "Vikram Aditya",
            "role_badge": "Math & Science Specialist",
            "qualification": "M.Sc. Physics • 11 Yrs",
            "bio": "Focuses on speed and conceptual mastery.",
            "is_active": True,
        },
    )
    assert m_add.status_code == 201
    mentor_id = m_add.json()["mentor"]["id"]

    # 4. Add and edit track record
    t_add = client.post(
        "/api/admin/track-records",
        json={
            "badge": "AIR 12 • Navodaya",
            "title_name": "Karan Patel",
            "description": "Timed mock tests boosted my confidence.",
            "is_active": True,
        },
    )
    assert t_add.status_code == 201
    track_id = t_add.json()["track_record"]["id"]
    t_edit = client.put(
        f"/api/admin/track-records/{track_id}",
        json={
            "badge": "AIR 10 • Navodaya",
            "title_name": "Karan Patel",
            "description": "Daily practice quizzes were game changing.",
            "is_active": True,
        },
    )
    assert t_edit.status_code == 200

    # Verify all reflected on public overview + teacher photo endpoint
    pub = client.get("/api/public/overview").json()
    assert pub["institute"]["phone"] == "+91 99999 88888"
    assert pub["institute"]["address"] == "Plot 42, Vidya Nagar, Near Central Library"
    assert pub["teacher_profile"]["name"] == "Vikram Aditya"
    assert pub["teacher_profile"]["has_photo"] is True
    assert "Top State Ranker Mentor" in pub["teacher_profile"]["achievements"]
    assert any(m["id"] == mentor_id and m["name"] == "Vikram Aditya" for m in pub["mentors"])
    assert any(r["id"] == track_id and r["badge"] == "AIR 10 • Navodaya" for r in pub["track_records"])

    photo_res = client.get("/api/public/teacher-photo")
    assert photo_res.status_code == 200
    assert photo_res.content.startswith(b"\x89PNG")


def test_health_security_headers_and_password_rotation(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers.get("X-Content-Type-Options") == "nosniff"
    assert health.headers.get("X-Frame-Options") == "SAMEORIGIN"

    # Demo hints are shown in development, hidden in production
    assert client.get("/api/auth/config").json()["show_demo_hints"] is True
    monkeypatch.setenv("SM_ENV", "production")
    assert client.get("/api/auth/config").json()["show_demo_hints"] is False
    monkeypatch.setenv("SM_ENV", "development")

    # Rotate admin password and verify new login works
    _login(client, "admin@studentmission.in", "Admin@123")
    chg = client.post(
        "/api/auth/change-password",
        json={"current_password": "Admin@123", "new_password": "NewStrongPassword!99"},
    )
    assert chg.status_code == 200

    client.post("/api/auth/logout")
    old_login = client.post("/api/auth/login", json={"email": "admin@studentmission.in", "password": "Admin@123"})
    assert old_login.status_code == 401
    _login(client, "admin@studentmission.in", "NewStrongPassword!99")


def test_postgres_compat_and_supabase_storage_and_vercel_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from fastapi import HTTPException

    from api.index import app as vercel_app
    from app.database import POSTGRES_SCHEMA_SQL, _CompatRow, _qmark_to_percent
    from app.storage import _ENSURED_BUCKETS, get_bytes, is_supabase_storage_enabled, put_bytes

    assert vercel_app.title == "Student Mission 2.0"

    # SQLite -> Postgres placeholder and row compatibility checks
    assert _qmark_to_percent("SELECT * FROM users WHERE email = ? AND bio != 'what?'") == (
        "SELECT * FROM users WHERE email = %s AND bio != 'what?'"
    )
    assert "AUTOINCREMENT" not in POSTGRES_SCHEMA_SQL
    assert "GENERATED BY DEFAULT AS IDENTITY" in POSTGRES_SCHEMA_SQL
    assert "DOUBLE PRECISION" in POSTGRES_SCHEMA_SQL

    row = _CompatRow({"cnt": 42, "name": "SM"})
    assert row["cnt"] == 42
    assert row[0] == 42

    # Mock Supabase Storage REST endpoints
    monkeypatch.setenv("SUPABASE_URL", "https://demo.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-secret")
    monkeypatch.setenv("SM_SUPABASE_BUCKET", "sm-test-bucket")
    _ENSURED_BUCKETS.clear()
    assert is_supabase_storage_enabled() is True

    stored: dict[str, tuple[bytes, str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/storage/v1/bucket":
            return httpx.Response(200, json={"name": "sm-test-bucket"})
        if request.method == "POST" and request.url.path.startswith("/storage/v1/object/sm-test-bucket/"):
            key = request.url.path.split("/storage/v1/object/sm-test-bucket/", 1)[1]
            stored[key] = (request.content, request.headers.get("content-type", "application/octet-stream"))
            return httpx.Response(200, json={"Key": key})
        if request.method == "GET" and request.url.path.startswith("/storage/v1/object/sm-test-bucket/"):
            key = request.url.path.split("/storage/v1/object/sm-test-bucket/", 1)[1]
            if key not in stored:
                return httpx.Response(404, json={"error": "not found"})
            data, ct = stored[key]
            return httpx.Response(200, content=data, headers={"content-type": ct})
        return httpx.Response(400)

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    put_bytes("qrs/test.svg", b"<svg>qr</svg>", content_type="image/svg+xml", client=mock_client)
    fetched, mime = get_bytes("qrs/test.svg", client=mock_client)
    assert fetched == b"<svg>qr</svg>"
    assert mime == "image/svg+xml"

    with pytest.raises(HTTPException) as exc:
        get_bytes("qrs/missing.svg", client=mock_client)
    assert exc.value.status_code == 404


def test_production_hardening_and_input_validation(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.auth import _get_secret_key
    from app.database import get_database_url

    # postgres:// URL normalization for PaaS compatibility
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example.com:6543/postgres")
    assert get_database_url() == "postgresql://user:pass@db.example.com:6543/postgres"
    monkeypatch.delenv("DATABASE_URL", raising=False)

    # Production requires explicit SM_SECRET_KEY
    monkeypatch.setenv("SM_ENV", "production")
    monkeypatch.delenv("SM_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        _get_secret_key()
    monkeypatch.setenv("SM_ENV", "development")
    monkeypatch.setenv("SM_SECRET_KEY", "test-secret-key-for-pytest")

    _login(client, "admin@studentmission.in", "Admin@123")

    # Reject unsafe external_url schemes
    bad_url = client.post(
        "/api/admin/materials",
        data={
            "title": "Bad Link",
            "subject": "Math",
            "description": "",
            "target_all": "true",
            "group_ids": "[]",
            "external_url": "javascript:alert(1)",
        },
    )
    assert bad_url.status_code == 400

    # Reject malformed target group BEFORE persisting upload file
    upload_dir = tmp_path / "uploads"
    materials_dir = upload_dir / "materials"
    before_files = set(materials_dir.glob("*")) if materials_dir.exists() else set()
    bad_grp = client.post(
        "/api/admin/materials",
        data={
            "title": "Orphan Check",
            "subject": "Math",
            "description": "",
            "target_all": "false",
            "group_ids": "[]",
            "external_url": "",
        },
        files={"file": ("orphan.txt", b"should not persist", "text/plain")},
    )
    assert bad_grp.status_code == 400
    after_files = set(materials_dir.glob("*")) if materials_dir.exists() else set()
    assert after_files == before_files

    # CSV import returns 400 (not 500) when required columns are missing
    q_res = client.post(
        "/api/admin/assessments",
        data={
            "title": "CSV Validation Quiz",
            "description": "Test CSV errors",
            "type": "quiz",
            "time_limit_minutes": "5",
            "negative_marking": "0",
            "allow_retakes": "true",
            "target_all": "true",
            "is_published": "true",
        },
    )
    assert q_res.status_code == 201
    quiz_id = q_res.json()["id"]
    bad_csv = client.post(
        f"/api/admin/assessments/{quiz_id}/questions/csv",
        files={"file": ("bad.csv", b"question,wrong_col\nWhat?,abc\n", "text/csv")},
    )
    assert bad_csv.status_code == 400

    # Paid mock payment proof rejects SVG uploads
    m_res = client.post(
        "/api/admin/assessments",
        data={
            "title": "SVG Block Mock",
            "description": "Reject SVG proof",
            "type": "mock_test",
            "time_limit_minutes": "10",
            "negative_marking": "0",
            "price_inr": "50",
            "upi_id": "sm2@upi",
            "target_all": "true",
            "is_published": "true",
        },
    )
    assert m_res.status_code == 201
    mock_id = m_res.json()["id"]
    _login(client, "student@studentmission.in", "Student@123")
    svg_pay = client.post(
        f"/api/student/mock-tests/{mock_id}/pay",
        data={"utr_number": "UTRSVG123456"},
        files={"screenshot": ("evil.svg", b"<svg onload='alert(1)'></svg>", "image/svg+xml")},
    )
    assert svg_pay.status_code == 400


def test_login_expected_role_blocks_cross_portal_login(client: TestClient) -> None:
    # Admin credentials rejected on Student portal login (no session cookie set)
    client.post("/api/auth/logout")
    wrong_stu = client.post(
        "/api/auth/login",
        json={"email": "admin@studentmission.in", "password": "Admin@123", "expected_role": "student"},
    )
    assert wrong_stu.status_code == 403
    assert "Admin Panel" in wrong_stu.json()["detail"]
    assert client.get("/api/auth/me").json()["user"] is None

    # Student credentials rejected on Admin panel login (no session cookie set)
    wrong_adm = client.post(
        "/api/auth/login",
        json={"email": "student@studentmission.in", "password": "Student@123", "expected_role": "admin"},
    )
    assert wrong_adm.status_code == 403
    assert "Student Portal" in wrong_adm.json()["detail"]
    assert client.get("/api/auth/me").json()["user"] is None

    # Matching expected_role succeeds
    ok_stu = client.post(
        "/api/auth/login",
        json={"email": "student@studentmission.in", "password": "Student@123", "expected_role": "student"},
    )
    assert ok_stu.status_code == 200
    assert ok_stu.json()["user"]["role"] == "student"

    ok_adm = client.post(
        "/api/auth/login",
        json={"email": "admin@studentmission.in", "password": "Admin@123", "expected_role": "admin"},
    )
    assert ok_adm.status_code == 200
    assert ok_adm.json()["user"]["role"] == "admin"


def test_security_audit_hardening_fixes(client: TestClient) -> None:
    from app.deps import ALLOWED_LINK_TABLES, student_can_access

    # 1. CSP & Permissions-Policy headers
    home = client.get("/")
    assert "Content-Security-Policy" in home.headers
    assert "script-src 'self'" in home.headers["Content-Security-Policy"]
    assert home.headers.get("Permissions-Policy") == "camera=(), microphone=(), geolocation=()"

    # 2. Cross-origin CSRF Origin check blocks untrusted origins WITH full security headers
    csrf_res = client.post(
        "/api/public/enquiries",
        headers={"Origin": "https://evil.example.com"},
        json={"name": "Bad", "phone": "9876543210", "target_program": "Foundation", "mode": "Offline"},
    )
    assert csrf_res.status_code == 403
    assert csrf_res.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert csrf_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert csrf_res.headers.get("Permissions-Policy") == "camera=(), microphone=(), geolocation=()"
    assert csrf_res.headers.get("Cache-Control") == "no-store"

    # 3. Registration email & 8-char password enforcement
    bad_email = client.post(
        "/api/auth/register",
        json={
            "name": "Bad Email",
            "email": "not-an-email",
            "phone": "9876543210",
            "password": "StrongPassword1",
            "otp_code": "123456",
            "consent_accepted": True,
        },
    )
    assert bad_email.status_code == 400
    short_pw = client.post(
        "/api/auth/register",
        json={
            "name": "Short Pw",
            "email": "shortpw@example.com",
            "phone": "9876543210",
            "password": "short",
            "otp_code": "123456",
            "consent_accepted": True,
        },
    )
    assert short_pw.status_code == 422

    # 4. Session revocation on logout & password change (token_version)
    _login(client, "student@studentmission.in", "Student@123")
    old_cookie = client.cookies.get("sm_session")
    assert old_cookie
    chg = client.post(
        "/api/auth/change-password",
        json={"current_password": "Student@123", "new_password": "RotatedPassword!9"},
    )
    assert chg.status_code == 200
    # Current client still authenticated via rotated cookie
    assert client.get("/api/auth/me").json()["user"] is not None
    # Replay of old cookie must fail
    client.cookies.clear()
    client.cookies.set("sm_session", old_cookie)
    assert client.get("/api/auth/me").json()["user"] is None
    # Login with new password, then logout revokes that token too
    client.cookies.clear()
    _login(client, "student@studentmission.in", "RotatedPassword!9")
    revoked_cookie = client.cookies.get("sm_session")
    client.post("/api/auth/logout")
    client.cookies.clear()
    client.cookies.set("sm_session", revoked_cookie)
    assert client.get("/api/auth/me").json()["user"] is None
    client.cookies.clear()

    # 5. Magic-byte upload validation rejects disguised non-PNG file
    _login(client, "admin@studentmission.in", "Admin@123")
    fake_png = client.post(
        "/api/admin/assessments",
        data={
            "title": "Fake QR Test",
            "description": "Reject fake PNG",
            "type": "mock_test",
            "time_limit_minutes": "10",
            "negative_marking": "0",
            "price_inr": "50",
            "upi_id": "",
            "target_all": "true",
            "is_published": "true",
        },
        files={"qr_image": ("fake.png", b"NOT_A_REAL_PNG_FILE", "image/png")},
    )
    assert fake_png.status_code == 400

    # 6. WhatsApp validation rejects non-digits / too short
    bad_wa = client.put(
        "/api/admin/settings",
        json={
            "institute_name": "Student Mission 2.0",
            "tagline": "Test tagline",
            "announcement_text": "",
            "phone": "+91 98000 00001",
            "whatsapp": "abc-not-a-number",
            "email": "admissions@studentmission.in",
            "address": "Main Road Campus",
            "timings": "Mon-Sat 8-6",
        },
    )
    assert bad_wa.status_code == 422

    # 7. Internal link table allowlist blocks arbitrary identifiers
    assert "notice_groups" in ALLOWED_LINK_TABLES
    with pytest.raises(ValueError):
        student_can_access(None, 1, 0, "users; DROP TABLE users;--", "id", 1)

    # 8. DB-backed login rate limit triggers 429 after 10 failures
    client.post("/api/auth/logout")
    for _ in range(10):
        r = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "wrong"})
        assert r.status_code == 401
    blocked = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "wrong"})
    assert blocked.status_code == 429


def test_email_otp_registration_and_forgot_password_flows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from app.email_service import send_otp_email

    # 1. Brevo HTTP API payload check via MockTransport
    captured: list[dict] = []

    def brevo_handler(request: httpx.Request) -> httpx.Response:
        import json as _json
        assert request.url.path == "/v3/smtp/email"
        assert request.headers.get("api-key") == "test-brevo-key"
        captured.append(_json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"messageId": "<msg-1>"})

    monkeypatch.setenv("BREVO_API_KEY", "test-brevo-key")
    monkeypatch.setenv("SM_EMAIL_FROM", "sender@example.com")
    mock_http = httpx.Client(transport=httpx.MockTransport(brevo_handler))
    assert send_otp_email("new@example.com", "482913", "register", "Riya", client=mock_http) is True
    assert captured[0]["to"][0]["email"] == "new@example.com"
    assert "482913" in captured[0]["htmlContent"]

    # 2. Missing BREVO_API_KEY fails closed with 503 in production
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setenv("SM_ENV", "production")
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        send_otp_email("new@example.com", "111222", "register")
    assert exc.value.status_code == 503
    monkeypatch.setenv("SM_ENV", "development")

    # 3. Full two-step Student Registration with DPDP consent + OTP verification
    monkeypatch.setenv("SM_ALLOW_DEV_OTP", "true")
    # Legal pages served cleanly under CSP
    priv_res = client.get("/privacy")
    assert priv_res.status_code == 200 and "DPDP Act" in priv_res.text and "Grievance Officer" in priv_res.text
    terms_res = client.get("/terms")
    assert terms_res.status_code == 200 and "Usage of Personal Data" in terms_res.text

    # Reject OTP request and registration without explicit consent
    no_consent_otp = client.post(
        "/api/auth/register/send-otp",
        json={
            "name": "Riya Patel",
            "email": "riya@studentmission.in",
            "phone": "9876543210",
            "password": "RiyaPassword!1",
            "consent_accepted": False,
        },
    )
    assert no_consent_otp.status_code == 400

    send_res = client.post(
        "/api/auth/register/send-otp",
        json={
            "name": "Riya Patel",
            "email": "riya@studentmission.in",
            "phone": "9876543210",
            "password": "RiyaPassword!1",
            "consent_accepted": True,
            "guardian_consent": True,
        },
    )
    assert send_res.status_code == 200
    reg_otp = send_res.json()["dev_otp"]
    assert len(reg_otp) == 6 and reg_otp.isdigit()

    # Wrong OTP fails
    bad_reg = client.post(
        "/api/auth/register",
        json={
            "name": "Riya Patel",
            "email": "riya@studentmission.in",
            "phone": "9876543210",
            "password": "RiyaPassword!1",
            "otp_code": "000000" if reg_otp != "000000" else "999999",
            "consent_accepted": True,
        },
    )
    assert bad_reg.status_code == 400

    # Valid OTP without consent still rejected
    no_consent_reg = client.post(
        "/api/auth/register",
        json={
            "name": "Riya Patel",
            "email": "riya@studentmission.in",
            "phone": "9876543210",
            "password": "RiyaPassword!1",
            "otp_code": reg_otp,
            "consent_accepted": False,
        },
    )
    assert no_consent_reg.status_code == 400

    # Correct OTP + consent creates student account & records DPDP audit columns
    ok_reg = client.post(
        "/api/auth/register",
        json={
            "name": "Riya Patel",
            "email": "riya@studentmission.in",
            "phone": "9876543210",
            "password": "RiyaPassword!1",
            "otp_code": reg_otp,
            "consent_accepted": True,
            "guardian_consent": True,
        },
    )
    assert ok_reg.status_code == 201
    assert ok_reg.json()["user"]["role"] == "student"

    from app.database import get_connection
    conn = get_connection()
    c_row = conn.execute(
        "SELECT consent_accepted, consent_at, consent_version, is_minor_guardian_consent FROM users WHERE email = 'riya@studentmission.in'"
    ).fetchone()
    conn.close()
    assert c_row["consent_accepted"] == 1
    assert c_row["consent_version"] == "2026-12-22"
    assert c_row["is_minor_guardian_consent"] == 1
    assert c_row["consent_at"]

    # 4. Forgot password returns generic message for unknown email (no enumeration)
    unk = client.post("/api/auth/forgot-password/send-otp", json={"email": "nobody@example.com"})
    assert unk.status_code == 200
    assert "dev_otp" not in unk.json()

    # 5. Student Forgot Password resets password and revokes old session cookie
    old_stu_cookie = client.cookies.get("sm_session")
    fp_stu = client.post(
        "/api/auth/forgot-password/send-otp",
        json={"email": "riya@studentmission.in", "expected_role": "student"},
    )
    assert fp_stu.status_code == 200
    stu_reset_otp = fp_stu.json()["dev_otp"]

    # Wrong portal role blocked on reset WITHOUT consuming the valid OTP
    wrong_role_reset = client.post(
        "/api/auth/forgot-password/reset",
        json={
            "email": "riya@studentmission.in",
            "otp_code": stu_reset_otp,
            "new_password": "RiyaNewPassword!9",
            "expected_role": "admin",
        },
    )
    assert wrong_role_reset.status_code == 403

    # Same valid OTP still works on the matching student portal
    ok_reset = client.post(
        "/api/auth/forgot-password/reset",
        json={
            "email": "riya@studentmission.in",
            "otp_code": stu_reset_otp,
            "new_password": "RiyaNewPassword!9",
            "expected_role": "student",
        },
    )
    assert ok_reset.status_code == 200

    # Old cookie revoked
    client.cookies.clear()
    client.cookies.set("sm_session", old_stu_cookie)
    assert client.get("/api/auth/me").json()["user"] is None
    client.cookies.clear()
    _login(client, "riya@studentmission.in", "RiyaNewPassword!9")

    # 6. Admin Forgot Password OTP reset works end-to-end
    fp_adm = client.post(
        "/api/auth/forgot-password/send-otp",
        json={"email": "admin@studentmission.in", "expected_role": "admin"},
    )
    assert fp_adm.status_code == 200
    adm_otp = fp_adm.json()["dev_otp"]
    adm_reset = client.post(
        "/api/auth/forgot-password/reset",
        json={
            "email": "admin@studentmission.in",
            "otp_code": adm_otp,
            "new_password": "AdminNewStrongPass!88",
            "expected_role": "admin",
        },
    )
    assert adm_reset.status_code == 200
    _login(client, "admin@studentmission.in", "AdminNewStrongPass!88")

    # 7. OTP max-attempt lockout (5 wrong attempts invalidate the OTP)
    lock_otp = client.post(
        "/api/auth/forgot-password/send-otp",
        json={"email": "riya@studentmission.in", "expected_role": "student"},
    ).json()["dev_otp"]
    wrong_code = "111111" if lock_otp != "111111" else "222222"
    for idx in range(4):
        res = client.post(
            "/api/auth/forgot-password/reset",
            json={"email": "riya@studentmission.in", "otp_code": wrong_code, "new_password": "AnotherPassword!9"},
        )
        assert res.status_code == 400, (idx, res.text)
    lock_res = client.post(
        "/api/auth/forgot-password/reset",
        json={"email": "riya@studentmission.in", "otp_code": wrong_code, "new_password": "AnotherPassword!9"},
    )
    assert lock_res.status_code == 429

    # 8. Admin SVG upload blocked, audit logs populated, and CSP-safe analytics script served
    svg_qr = client.post(
        "/api/admin/assessments",
        data={
            "title": "Admin SVG Block",
            "description": "Block admin SVG",
            "type": "mock_test",
            "time_limit_minutes": "10",
            "negative_marking": "0",
            "price_inr": "50",
            "upi_id": "",
            "target_all": "true",
            "is_published": "true",
        },
        files={"qr_image": ("evil.svg", b"<svg></svg>", "image/svg+xml")},
    )
    assert svg_qr.status_code == 400
    assert client.get("/static/js/va.js").status_code == 200
    assert "window.va =" not in client.get("/").text

    mat_del = client.post(
        "/api/admin/materials",
        data={"title": "Temp Delete", "subject": "Math", "description": "", "target_all": "true", "group_ids": "[]", "external_url": ""},
        files={"file": ("temp.txt", b"delete me cleanly", "text/plain")},
    )
    assert mat_del.status_code == 201
    mid = mat_del.json()["id"]
    assert client.delete(f"/api/admin/materials/{mid}").status_code == 200
    logs = client.get("/api/admin/audit-logs")
    assert logs.status_code == 200
    assert any(row["action"] == "delete_material" for row in logs.json()["audit_logs"])


def test_turnstile_siteverify_and_csp_headers(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from fastapi import HTTPException
    from app.turnstile import verify_turnstile_token

    # CSP allows challenges.cloudflare.com for script, frame, and connect
    csp = client.get("/").headers.get("Content-Security-Policy", "")
    assert "https://challenges.cloudflare.com" in csp
    assert "frame-src 'self' https://challenges.cloudflare.com" in csp
    assert client.get("/static/js/turnstile.js").status_code == 200

    # Mock Turnstile Siteverify verifying success, action, and hostname
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4TESTSITEKEY")
    monkeypatch.setenv("TURNSTILE_SECRET", "test-turnstile-secret")
    monkeypatch.setenv("TURNSTILE_HOSTNAMES", "student-mission-2-0.vercel.app")

    used_tokens: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        from urllib.parse import parse_qs
        form = parse_qs(request.content.decode("utf-8"))
        tok = form.get("response", [""])[0]
        if tok in used_tokens:
            return httpx.Response(200, json={"success": False, "error-codes": ["timeout-or-duplicate"]})
        if tok == "valid-action-token":
            used_tokens.add(tok)
            return httpx.Response(200, json={
                "success": True,
                "action": "student_login",
                "hostname": "student-mission-2-0.vercel.app",
            })
        if tok == "wrong-host-token":
            return httpx.Response(200, json={
                "success": True,
                "action": "student_login",
                "hostname": "evil.example.com",
            })
        if tok == "wrong-action-token":
            return httpx.Response(200, json={
                "success": True,
                "action": "enquiry",
                "hostname": "student-mission-2-0.vercel.app",
            })
        return httpx.Response(200, json={"success": False, "error-codes": ["invalid-input-response"]})

    mock_cli = httpx.Client(transport=httpx.MockTransport(handler))
    # First redemption succeeds
    verify_turnstile_token("valid-action-token", "student_login", "1.2.3.4", client=mock_cli)
    # Replay rejected
    with pytest.raises(HTTPException) as exc:
        verify_turnstile_token("valid-action-token", "student_login", "1.2.3.4", client=mock_cli)
    assert exc.value.status_code == 403
    # Wrong hostname rejected
    with pytest.raises(HTTPException) as exc:
        verify_turnstile_token("wrong-host-token", "student_login", "1.2.3.4", client=mock_cli)
    assert exc.value.status_code == 403
    # Wrong action rejected
    with pytest.raises(HTTPException) as exc:
        verify_turnstile_token("wrong-action-token", "student_login", "1.2.3.4", client=mock_cli)
    assert exc.value.status_code == 403
    # Missing token rejected on live route
    missing = client.post("/api/auth/login", json={"email": "student@studentmission.in", "password": "Student@123", "expected_role": "student"})
    assert missing.status_code == 403
    assert client.get("/api/auth/config").json()["turnstile_enabled"] is True
    assert client.get("/api/auth/config").json()["turnstile_sitekey"] == "0x4TESTSITEKEY"




