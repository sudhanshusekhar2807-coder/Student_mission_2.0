"""Tests for features #1, #2, #3, #5, #6, and #7 (analytics/leaderboard, email alerts,
wrong-answer revision bank, doubt desk, enquiry pipeline + safe CSV exports, DPDP self-service).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_sm_features.db"
    upload_dir = tmp_path / "uploads"
    monkeypatch.setenv("SM_DB_PATH", str(db_file))
    monkeypatch.setenv("SM_UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("SM_SECRET_KEY", "test-secret-key-for-pytest-new-features")

    from app.main import app

    with TestClient(app) as tc:
        yield tc


def _login(tc: TestClient, email: str, password: str) -> None:
    res = tc.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text


def _logout(tc: TestClient) -> None:
    tc.post("/api/auth/logout")
    tc.cookies.clear()


def _create_quiz_with_questions(tc: TestClient, target_all: bool = True, group_ids: str = "") -> tuple[int, list[int]]:
    res = tc.post(
        "/api/admin/assessments",
        data={
            "title": "Feature Test Quiz",
            "description": "Testing analytics and revision",
            "type": "quiz",
            "time_limit_minutes": "15",
            "negative_marking": "0.25",
            "allow_retakes": "true",
            "target_all": "true" if target_all else "false",
            "group_ids": group_ids,
            "is_published": "true",
        },
    )
    assert res.status_code == 201, res.text
    aid = res.json()["id"]
    q_res = tc.post(
        f"/api/admin/assessments/{aid}/questions",
        json={
            "questions": [
                {
                    "question_text": "What is 6 * 7?",
                    "option_a": "40",
                    "option_b": "42",
                    "option_c": "44",
                    "option_d": "48",
                    "correct_option": "B",
                    "marks": 2,
                    "explanation": "6 times 7 equals 42.",
                },
                {
                    "question_text": "Capital of India?",
                    "option_a": "Mumbai",
                    "option_b": "Kolkata",
                    "option_c": "New Delhi",
                    "option_d": "Chennai",
                    "correct_option": "C",
                    "marks": 2,
                    "explanation": "New Delhi is the capital of India.",
                },
            ]
        },
    )
    assert q_res.status_code == 201, q_res.text
    detail = tc.get(f"/api/admin/assessments/{aid}").json()["assessment"]
    return aid, [q["id"] for q in detail["questions"]]


def test_analytics_leaderboard_privacy_and_revision_bank(client: TestClient) -> None:
    _login(client, "admin@studentmission.in", "Admin@123")
    aid, qids = _create_quiz_with_questions(client, target_all=True)
    _logout(client)

    # Student 1 gets 1 right, 1 wrong
    _login(client, "student@studentmission.in", "Student@123")
    with patch("app.routes.student.send_test_result_email") as mock_mail:
        s1 = client.post(f"/api/student/assessments/{aid}/start").json()
        sub1 = client.post(
            f"/api/student/attempts/{s1['attempt']['id']}/submit",
            json={"answers": {str(qids[0]): "B", str(qids[1]): "A"}},
        )
        assert sub1.status_code == 200
        assert mock_mail.called
    _logout(client)

    # Student 2 opts out of leaderboard name display and gets both right
    _login(client, "priya@studentmission.in", "Student@123")
    pref = client.patch("/api/student/privacy/preferences", json={"show_on_leaderboard": False})
    assert pref.status_code == 200
    s2 = client.post(f"/api/student/assessments/{aid}/start").json()
    sub2 = client.post(
        f"/api/student/attempts/{s2['attempt']['id']}/submit",
        json={"answers": {str(qids[0]): "B", str(qids[1]): "C"}},
    )
    assert sub2.status_code == 200
    _logout(client)

    # Student 1 inspects analytics, leaderboard (Priya anonymized), scorecard rank, and revision bank
    _login(client, "student@studentmission.in", "Student@123")
    an = client.get("/api/student/analytics").json()
    assert an["summary"]["tests_taken"] == 1
    assert an["summary"]["total_correct"] == 1
    assert an["summary"]["total_wrong"] == 1
    assert an["summary"]["accuracy_pct"] == 50.0

    lb = client.get(f"/api/student/assessments/{aid}/leaderboard").json()
    assert lb["total_participants"] == 2
    assert lb["entries"][0]["display_name"] == "Anonymous Learner"
    assert lb["entries"][0]["is_me"] is False
    assert lb["entries"][1]["is_me"] is True
    assert lb["my_rank"] == 2

    attempt_detail = client.get(f"/api/student/attempts/{s1['attempt']['id']}").json()
    assert attempt_detail["rank"] == 2
    assert attempt_detail["total_participants"] == 2

    rev = client.get("/api/student/revision-bank?filter=wrong").json()
    assert rev["counts"]["wrong"] == 1
    assert rev["items"][0]["question_id"] == qids[1]

    # Bookmark Q0 and mark Q1 mastered
    assert client.post(f"/api/student/questions/{qids[0]}/revision", json={"bookmarked": True}).status_code == 200
    assert client.post(f"/api/student/questions/{qids[1]}/revision", json={"mastered": True}).status_code == 200
    rev_bm = client.get("/api/student/revision-bank?filter=bookmarked").json()
    assert [i["question_id"] for i in rev_bm["items"]] == [qids[0]]
    rev_wrong_after = client.get("/api/student/revision-bank?filter=wrong").json()
    assert rev_wrong_after["counts"]["wrong"] == 0
    assert rev_wrong_after["counts"]["mastered"] == 1


def test_doubt_desk_isolation_image_and_email(client: TestClient) -> None:
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    # Student 1 (group 1) posts a group-1 doubt with PNG
    _login(client, "student@studentmission.in", "Student@123")
    d_res = client.post(
        "/api/student/doubts",
        data={
            "subject": "Mathematics",
            "group_id": "1",
            "title": "Pythagoras triangle proof",
            "body": "How do I find the hypotenuse when sides are 3 and 4?",
        },
        files={"image": ("diagram.png", png_bytes, "image/png")},
    )
    assert d_res.status_code == 201, d_res.text
    did = d_res.json()["id"]
    assert client.get(f"/api/student/doubts/{did}/image").status_code == 200
    _logout(client)

    # Student 2 (group 2) cannot see or fetch Student 1's group-1 doubt image
    _login(client, "priya@studentmission.in", "Student@123")
    p_list = client.get("/api/student/doubts").json()["doubts"]
    assert all(d["id"] != did for d in p_list)
    assert client.get(f"/api/student/doubts/{did}/image").status_code == 403
    _logout(client)

    # Admin replies, marks resolved, sends email notification
    _login(client, "admin@studentmission.in", "Admin@123")
    with patch("app.routes.admin.send_doubt_reply_email") as mock_doubt_mail:
        r_res = client.post(
            f"/api/admin/doubts/{did}/reply",
            data={"body": "Use sqrt(3^2 + 4^2) = 5.", "mark_resolved": "true"},
        )
        assert r_res.status_code == 201
        assert r_res.json()["status"] == "resolved"
        assert mock_doubt_mail.called
    assert client.delete(f"/api/admin/doubts/{did}").status_code == 200


def test_enquiry_pipeline_csv_formula_safety_and_notice_email(client: TestClient) -> None:
    # Public enquiry with potential CSV formula injection payload
    e_res = client.post(
        "/api/public/enquiries",
        json={
            "name": "=cmd|' /C calc'!A0",
            "phone": "9988776655",
            "target_program": "Foundation",
            "mode": "Offline",
            "message": "+SUM(1,2)",
        },
    )
    assert e_res.status_code == 201
    eid = e_res.json()["id"]

    _login(client, "admin@studentmission.in", "Admin@123")
    upd = client.patch(
        f"/api/admin/enquiries/{eid}",
        json={"status": "contacted", "admin_note": "Called parent, demo Friday"},
    )
    assert upd.status_code == 200
    filtered = client.get("/api/admin/enquiries?status_filter=contacted").json()["enquiries"]
    assert len(filtered) == 1
    assert filtered[0]["admin_note"] == "Called parent, demo Friday"

    # CSV export neutralizes leading '=' and '+'
    csv_res = client.get("/api/admin/export/enquiries.csv")
    assert csv_res.status_code == 200
    text = csv_res.text
    assert "'=cmd|" in text
    assert "'+SUM(1,2)" in text

    assert client.get("/api/admin/export/students.csv").status_code == 200
    assert client.get("/api/admin/export/payments.csv").status_code == 200

    # Notice notify_email hook invoked
    with patch("app.routes.admin.send_batch_alert_email", return_value=2) as mock_batch:
        n_res = client.post(
            "/api/admin/notices",
            json={
                "title": "Holiday Alert",
                "body": "Institute closed tomorrow.",
                "priority": "urgent",
                "target_all": True,
                "group_ids": [],
                "notify_email": True,
            },
        )
        assert n_res.status_code == 201
        assert n_res.json()["emailed_count"] == 2
        assert mock_batch.called

    assert client.delete(f"/api/admin/enquiries/{eid}").status_code == 200


def test_dpdp_self_service_export_and_deletion_request(client: TestClient) -> None:
    _login(client, "student@studentmission.in", "Student@123")
    exp = client.get("/api/student/privacy/export")
    assert exp.status_code == 200
    assert "attachment" in exp.headers.get("content-disposition", "")
    bundle = exp.json()
    assert bundle["profile"]["email"] == "student@studentmission.in"
    assert "password_hash" not in bundle["profile"]

    req = client.post(
        "/api/student/privacy/requests",
        json={"request_type": "deletion", "details": "Moving out of town"},
    )
    assert req.status_code == 201
    rid = req.json()["id"]

    # Duplicate active request of same type rejected
    dup = client.post(
        "/api/student/privacy/requests",
        json={"request_type": "deletion", "details": "Duplicate"},
    )
    assert dup.status_code == 409
    _logout(client)

    _login(client, "admin@studentmission.in", "Admin@123")
    reqs = client.get("/api/admin/privacy-requests").json()["requests"]
    assert any(r["id"] == rid for r in reqs)
    rev = client.patch(
        f"/api/admin/privacy-requests/{rid}",
        json={"status": "in_review", "admin_note": "Verifying pending mock access"},
    )
    assert rev.status_code == 200
    assert client.get("/api/admin/dashboard").json()["pending_privacy_requests"] == 1


def test_ai_question_generator_and_student_ai_hints_with_cache_and_guards(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    _login(client, "admin@studentmission.in", "Admin@123")
    aid, qids = _create_quiz_with_questions(client, target_all=True)

    # Without GEMINI_API_KEY, dashboard reports ai_enabled=False and generator returns clean 503
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert client.get("/api/admin/dashboard").json()["ai_enabled"] is False
    missing_res = client.post(
        f"/api/admin/assessments/{aid}/questions/ai-generate",
        json={"topic": "Class 8 Algebra", "count": 2, "difficulty": "Medium"},
    )
    assert missing_res.status_code == 503

    # Mock Gemini HTTP response for MCQ generation
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")
    assert client.get("/api/admin/dashboard").json()["ai_enabled"] is True

    fake_mcq_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "questions": [
                                        {
                                            "question_text": "Solve: 2x + 4 = 10",
                                            "option_a": "x = 2",
                                            "option_b": "x = 3",
                                            "option_c": "x = 4",
                                            "option_d": "x = 5",
                                            "correct_option": "B",
                                            "explanation": "2x = 6 so x = 3.",
                                        }
                                    ]
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }
    with patch("app.ai_service._call_gemini", return_value=fake_mcq_resp) as mock_call:
        gen = client.post(
            f"/api/admin/assessments/{aid}/questions/ai-generate",
            json={"topic": "Linear equations", "count": 1, "difficulty": "Easy", "marks": 3},
        )
        assert gen.status_code == 200, gen.text
        data = gen.json()
        assert data["count"] == 1
        assert data["questions"][0]["correct_option"] == "B"
        assert data["questions"][0]["marks"] == 3.0
        assert mock_call.called

    # Student cannot get AI hint for a question BEFORE submitting the assessment (anti-cheat)
    _logout(client)
    _login(client, "student@studentmission.in", "Student@123")
    blocked = client.post(f"/api/student/questions/{qids[0]}/ai-hint")
    assert blocked.status_code == 403

    # Submit the quiz, then request AI hint -> generated once, second call served from cache
    start = client.post(f"/api/student/assessments/{aid}/start").json()
    client.post(
        f"/api/student/attempts/{start['attempt']['id']}/submit",
        json={"answers": {str(qids[0]): "A", str(qids[1]): "C"}},
    )
    with patch("app.routes.student.generate_question_hint", return_value="Hint: Multiply 6 by 7.") as mock_qh:
        h1 = client.post(f"/api/student/questions/{qids[0]}/ai-hint")
        assert h1.status_code == 200
        assert h1.json()["cached"] is False
        assert "Multiply 6 by 7" in h1.json()["hint"]

        h2 = client.post(f"/api/student/questions/{qids[0]}/ai-hint")
        assert h2.status_code == 200
        assert h2.json()["cached"] is True
        assert mock_qh.call_count == 1  # second hit served from DB cache!

    # Doubt AI hint cached + group-isolated
    dbt = client.post(
        "/api/student/doubts",
        data={
            "subject": "Math",
            "group_id": "1",
            "title": "Ratio doubt",
            "body": "Divide 100 in ratio 2:3.",
        },
    ).json()
    did = dbt["id"]
    with patch("app.routes.student.generate_doubt_hint", return_value="Sum parts 2+3=5, then 100/5=20.") as mock_dh:
        dh1 = client.post(f"/api/student/doubts/{did}/ai-hint")
        assert dh1.status_code == 200
        assert dh1.json()["cached"] is False
        dh2 = client.post(f"/api/student/doubts/{did}/ai-hint")
        assert dh2.status_code == 200
        assert dh2.json()["cached"] is True
        assert mock_dh.call_count == 1

    # Priya (group 2) cannot request AI hint on Group 1 doubt
    _logout(client)
    _login(client, "priya@studentmission.in", "Student@123")
    assert client.post(f"/api/student/doubts/{did}/ai-hint").status_code == 403


def test_pwa_assets_anticheat_topic_radar_coupons_and_whatsapp_data(client: TestClient) -> None:
    # 1. PWA manifest & service worker served cleanly at root scope
    mf = client.get("/manifest.webmanifest")
    assert mf.status_code == 200
    assert mf.json()["short_name"] == "SM 2.0"
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"

    # 2. Admin creates anti-cheat shuffled mock test with topic-tagged questions + coupons
    _login(client, "admin@studentmission.in", "Admin@123")
    mk_res = client.post(
        "/api/admin/assessments",
        data={
            "title": "Scholar Mock #1",
            "description": "Anti-cheat mock",
            "type": "mock_test",
            "time_limit_minutes": "20",
            "price_inr": "100",
            "upi_id": "sm@upi",
            "target_all": "true",
            "is_published": "true",
            "shuffle_questions": "true",
            "anti_cheat_enabled": "true",
            "max_tab_switches": "2",
        },
    )
    assert mk_res.status_code == 201, mk_res.text
    mk_id = mk_res.json()["id"]

    q_res = client.post(
        f"/api/admin/assessments/{mk_id}/questions",
        json={
            "questions": [
                {
                    "question_text": "10% of 200 = ?",
                    "option_a": "10", "option_b": "20", "option_c": "30", "option_d": "40",
                    "correct_option": "B", "marks": 2, "topic": "Percentage",
                },
                {
                    "question_text": "Square root of 144?",
                    "option_a": "10", "option_b": "11", "option_c": "12", "option_d": "14",
                    "correct_option": "C", "marks": 2, "topic": "Algebra",
                },
                {
                    "question_text": "20% of 150 = ?",
                    "option_a": "20", "option_b": "25", "option_c": "30", "option_d": "35",
                    "correct_option": "C", "marks": 2, "topic": "Percentage",
                },
            ]
        },
    )
    assert q_res.status_code == 201

    # Coupons: NAVO50 (50% off), FREE1 (100% off, max 1 use)
    assert client.post("/api/admin/coupons", json={"code": "NAVO50", "discount_percent": 50, "max_uses": 5}).status_code == 201
    c_free = client.post("/api/admin/coupons", json={"code": "FREE1", "discount_percent": 100, "max_uses": 1})
    assert c_free.status_code == 201
    _logout(client)

    # 3. Student applies 50% coupon, then claims 100% scholarship coupon for free instant unlock
    _login(client, "student@studentmission.in", "Student@123")
    prev = client.post(f"/api/student/mock-tests/{mk_id}/apply-coupon", json={"code": "NAVO50"})
    assert prev.status_code == 200
    assert prev.json()["final_price"] == 50
    assert prev.json()["is_free"] is False

    claim = client.post(f"/api/student/mock-tests/{mk_id}/claim-free", json={"code": "FREE1"})
    assert claim.status_code == 201, claim.text

    # Start attempt -> answer 1 Percentage wrong & 1 Algebra right -> hit anti-cheat auto-submit on 2nd switch
    started = client.post(f"/api/student/assessments/{mk_id}/start").json()
    att_id = started["attempt"]["id"]
    assert started["assessment"]["anti_cheat_enabled"] is True
    assert started["assessment"]["shuffle_questions"] is True
    qs_by_topic = {q["question_text"]: q["id"] for q in started["questions"]}

    client.post(
        f"/api/student/attempts/{att_id}/save",
        json={
            "answers": {
                str(qs_by_topic["10% of 200 = ?"]): "A",      # wrong Percentage
                str(qs_by_topic["Square root of 144?"]): "C",  # right Algebra
            }
        },
    )
    v1 = client.post(f"/api/student/attempts/{att_id}/violation", json={"event": "tab_switch"})
    assert v1.status_code == 200
    assert v1.json()["tab_switches"] == 1
    assert v1.json()["auto_submitted"] is False

    v2 = client.post(f"/api/student/attempts/{att_id}/violation", json={"event": "tab_switch"})
    assert v2.status_code == 200
    assert v2.json()["tab_switches"] == 2
    assert v2.json()["auto_submitted"] is True

    # 4. Analytics includes Gamification (XP, Streak, Badges) + Topic Radar + 7-Day Focus Plan
    an = client.get("/api/student/analytics").json()
    assert an["gamification"]["xp"] >= 22
    assert an["gamification"]["current_streak"] >= 1
    assert any(b["id"] == "first_step" and b["unlocked"] for b in an["gamification"]["badges"])
    topics = {t["topic"]: t for t in an["topic_mastery"]}
    assert topics["Percentage"]["status"] == "weak"
    assert topics["Algebra"]["status"] == "strong"
    assert len(an["focus_plan"]) == 7
    assert an["focus_plan"][0]["topic"] == "Percentage"
    _logout(client)

    # 5. FREE1 coupon max_uses=1 prevents second student from claiming it
    _login(client, "priya@studentmission.in", "Student@123")
    blocked_cpn = client.post(f"/api/student/mock-tests/{mk_id}/claim-free", json={"code": "FREE1"})
    assert blocked_cpn.status_code == 400
    _logout(client)

    # 6. Admin results include phone, rank, percentile, accuracy, and tab_switches for WhatsApp report
    _login(client, "admin@studentmission.in", "Admin@123")
    res_list = client.get(f"/api/admin/assessments/{mk_id}/results").json()["results"]
    assert len(res_list) == 1
    assert res_list[0]["student_phone"]
    assert res_list[0]["rank"] == 1
    assert res_list[0]["tab_switches"] == 2

    stus = client.get("/api/admin/students").json()["students"]
    stu1 = next(s for s in stus if s["email"] == "student@studentmission.in")
    assert stu1["latest_attempt"]["assessment_title"] == "Scholar Mock #1"


def test_scholarship_page_and_verified_certificates_lifecycle(client: TestClient) -> None:
    # Public pages serve cleanly
    assert client.get("/scholarship").status_code == 200
    assert client.get("/verify").status_code == 200
    assert client.get("/verify/SM2-2026-DEMO").status_code == 200

    sch_pub = client.get("/api/public/scholarship")
    assert sch_pub.status_code == 200
    assert sch_pub.json()["campaign"]["title"]

    # Admin updates scholarship campaign
    _login(client, "admin@studentmission.in", "Admin@123")
    upd = client.put(
        "/api/admin/scholarship",
        json={
            "is_active": True,
            "badge_text": "OPEN NOW",
            "title": "January Talent Test 2027",
            "subtitle": "Win 100% scholarship mock unlocks!",
            "exam_date_iso": "2027-01-15T10:00:00+05:30",
            "duration_minutes": 60,
            "mode": "Online",
            "syllabus_items": ["Math", "Reasoning"],
            "prizes": ["Top 3 Free Mock Series"],
            "reward_coupon_hint": "Use winner code",
            "registration_note": "Free OTP signup",
        },
    )
    assert upd.status_code == 200
    assert client.get("/api/public/scholarship").json()["campaign"]["title"] == "January Talent Test 2027"

    # Create quiz, student gets 100% and claims verified certificate
    aid, qids = _create_quiz_with_questions(client, target_all=True)
    _logout(client)

    _login(client, "student@studentmission.in", "Student@123")
    s1 = client.post(f"/api/student/assessments/{aid}/start").json()
    att_id = s1["attempt"]["id"]
    client.post(
        f"/api/student/attempts/{att_id}/submit",
        json={"answers": {str(qids[0]): "B", str(qids[1]): "C"}},
    )
    c1 = client.post(f"/api/student/attempts/{att_id}/certificate")
    assert c1.status_code == 200, c1.text
    code = c1.json()["certificate"]["code"]
    assert code.startswith("SM2-")
    # Idempotent re-claim returns same code
    c2 = client.post(f"/api/student/attempts/{att_id}/certificate")
    assert c2.json()["certificate"]["code"] == code
    assert c2.json()["newly_issued"] is False
    assert len(client.get("/api/student/certificates").json()["certificates"]) == 1
    _logout(client)

    # Public verify confirms authenticity WITHOUT leaking email or phone
    ver = client.get(f"/api/public/verify/{code}")
    assert ver.status_code == 200
    v_data = ver.json()
    assert v_data["verified"] is True
    assert "email" not in v_data["certificate"]
    assert "phone" not in v_data["certificate"]
    assert client.get("/api/public/verify/SM2-0000-FAKE").status_code == 404

    # Admin revokes certificate -> verification immediately returns 404
    _login(client, "admin@studentmission.in", "Admin@123")
    certs = client.get("/api/admin/certificates").json()["certificates"]
    cid = next(c["id"] for c in certs if c["code"] == code)
    assert client.delete(f"/api/admin/certificates/{cid}").status_code == 200
    assert client.get(f"/api/public/verify/{code}").status_code == 404


def test_qotd_flashcards_and_tuition_fee_ledger(client: TestClient) -> None:
    # 1. QOTD: auto-picks from seeded published questions if unscheduled, awards Bonus XP & Hall of Fame
    _login(client, "student@studentmission.in", "Student@123")
    q1 = client.get("/api/student/qotd")
    assert q1.status_code == 200
    assert q1.json()["qotd"] is not None
    assert "correct_option" not in q1.json()["qotd"]
    ans = client.post("/api/student/qotd/answer", json={"selected_option": "A"})
    assert ans.status_code == 200
    assert ans.json()["xp_earned"] in (5, 15)
    # Second answer attempt is idempotent (0 extra XP)
    ans2 = client.post("/api/student/qotd/answer", json={"selected_option": "B"})
    assert ans2.json()["already_answered"] is True
    assert ans2.json()["xp_earned"] == 0
    q_after = client.get("/api/student/qotd").json()
    assert q_after["qotd"]["answered"] is True
    assert len(q_after["hall_of_fame"]) == 1

    # 2. Student generates personal AI flashcard deck (mocked Gemini)
    fake_deck = {
        "title": "SI & CI Mastery",
        "cards": [
            {"front": "Simple Interest formula?", "back": "(P * R * T) / 100"},
            {"front": "CI Amount formula?", "back": "P * (1 + R/100)^T"},
            {"front": "SI for 1 yr vs CI for 1 yr?", "back": "Equal when compounded annually"},
        ],
        "formula_sheet": "1. SI = PRT/100\n2. A = P(1+R/100)^T",
    }
    with patch("app.routes.student.generate_flashcards_and_formulas", return_value=fake_deck):
        df = client.post(
            "/api/student/flashcards/ai-generate",
            json={"chapter": "Simple & Compound Interest", "subject": "Math", "card_count": 3},
        )
        assert df.status_code == 201, df.text
        stu_deck_id = df.json()["deck"]["id"]
    _logout(client)

    # Admin publishes curated deck (visible to all) + manages fee ledger
    _login(client, "admin@studentmission.in", "Admin@123")
    with patch("app.routes.admin.generate_flashcards_and_formulas", return_value=fake_deck):
        af = client.post(
            "/api/admin/flashcards/ai-generate",
            json={"chapter": "Ratio", "subject": "Math", "card_count": 3},
        )
        assert af.status_code == 201
    _logout(client)

    # Priya (other student) sees admin curated deck, NOT Student 1's personal deck
    _login(client, "priya@studentmission.in", "Student@123")
    priya_decks = client.get("/api/student/flashcards").json()["decks"]
    assert all(d["id"] != stu_deck_id for d in priya_decks)
    assert any(d["owner_role"] == "admin" for d in priya_decks)
    _logout(client)

    # 3. Tuition Fee Ledger: bulk generate for Group 1, record partial -> paid, remind, export CSV
    _login(client, "admin@studentmission.in", "Admin@123")
    fc = client.post(
        "/api/admin/fees",
        json={"group_id": 1, "month_label": "Jan 2027", "title": "Foundation Tuition", "amount_due": 1500, "due_date": "2027-01-05"},
    )
    assert fc.status_code == 201, fc.text
    assert fc.json()["created_count"] >= 1
    fees = client.get("/api/admin/fees?status_filter=due").json()["fees"]
    fid = fees[0]["id"]

    # Partial payment
    p1 = client.patch(f"/api/admin/fees/{fid}", json={"amount_paid": 500, "payment_mode": "UPI"})
    assert p1.status_code == 200
    assert p1.json()["status"] == "partial"

    # Full payment triggers Brevo receipt email hook
    with patch("app.routes.admin.send_fee_reminder_email", return_value=True) as mock_fee_mail:
        p2 = client.patch(f"/api/admin/fees/{fid}", json={"amount_paid": 1500, "payment_mode": "Cash"})
        assert p2.status_code == 200
        assert p2.json()["status"] == "paid"
        assert mock_fee_mail.called
        r_res = client.post(f"/api/admin/fees/{fid}/remind")
        assert r_res.status_code == 200
        assert r_res.json()["sent"] is True

    csv_res = client.get("/api/admin/export/fees.csv")
    assert csv_res.status_code == 200
    assert "SMF-" in csv_res.text
    _logout(client)

    # Student sees own fee record & receipt
    _login(client, "student@studentmission.in", "Student@123")
    my_fees = client.get("/api/student/fees").json()
    assert my_fees["summary"]["total_paid"] == 1500
    assert my_fees["summary"]["total_pending"] == 0
    assert my_fees["fees"][0]["receipt_no"].startswith("SMF-")




