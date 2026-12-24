"""Transactional email service using Brevo HTTP API for real OTP verification and password resets."""

from __future__ import annotations

import html
import os
from typing import Optional

import httpx
from fastapi import HTTPException, status

from app.auth import is_production

BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def is_email_configured() -> bool:
    """Return True when Brevo API key is configured."""
    return bool(os.environ.get("BREVO_API_KEY", "").strip())


def _sender_config() -> tuple[str, str]:
    email = os.environ.get("SM_EMAIL_FROM", "sudhanshusekhar2807@gmail.com").strip()
    name = os.environ.get("SM_EMAIL_FROM_NAME", "Student Mission 2.0").strip() or "Student Mission 2.0"
    return email, name


def send_otp_email(
    to_email: str,
    otp_code: str,
    purpose: str,
    recipient_name: str = "",
    client: Optional[httpx.Client] = None,
) -> bool:
    """Send a 6-digit OTP email via Brevo API.

    Returns True when delivered via Brevo. In non-production mode without BREVO_API_KEY,
    returns False so local development/tests can run cleanly when SM_ALLOW_DEV_OTP is enabled.
    """
    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    if not api_key:
        if is_production():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Email OTP service is not configured yet. Please contact the administrator.",
            )
        return False

    sender_email, sender_name = _sender_config()
    safe_name = html.escape((recipient_name or "Learner").strip())
    safe_code = html.escape(otp_code)

    if purpose == "register":
        subject = f"{otp_code} is your Student Mission 2.0 verification OTP"
        heading = "Verify Your Email Address"
        intro = "Use the one-time password below to complete your Student Portal registration."
    else:
        subject = f"{otp_code} is your Student Mission 2.0 password reset OTP"
        heading = "Password Reset Request"
        intro = "Use the one-time password below to reset your Student Mission 2.0 account password."

    html_body = f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:520px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;background:#ffffff;">
      <h2 style="margin:0 0 8px;color:#0f172a;">{heading}</h2>
      <p style="color:#475569;font-size:14px;line-height:1.5;">Hello {safe_name},</p>
      <p style="color:#475569;font-size:14px;line-height:1.5;">{intro}</p>
      <div style="margin:20px 0;padding:16px;text-align:center;background:#f8fafc;border:1px dashed #1e3a8a;border-radius:10px;">
        <span style="font-size:32px;font-weight:800;letter-spacing:8px;color:#1e3a8a;">{safe_code}</span>
      </div>
      <p style="color:#64748b;font-size:13px;line-height:1.5;">
        This OTP is valid for <strong>10 minutes</strong> and can only be used once.
        Do not share this code with anyone.
      </p>
      <p style="color:#94a3b8;font-size:12px;margin-top:20px;">
        If you did not request this email, you can safely ignore it.
      </p>
    </div>
    """
    text_body = (
        f"Hello {recipient_name or 'Learner'},\n\n"
        f"{intro}\n\n"
        f"OTP: {otp_code}\n\n"
        "This OTP expires in 10 minutes and can only be used once. Do not share it with anyone.\n"
        "— Student Mission 2.0"
    )

    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email, **({"name": recipient_name.strip()} if recipient_name.strip() else {})}],
        "subject": subject,
        "htmlContent": html_body,
        "textContent": text_body,
    }
    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    own_client = client is None
    cli = client or httpx.Client(timeout=15.0)
    try:
        resp = cli.post(BREVO_EMAIL_ENDPOINT, headers=headers, json=payload)
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to reach email service right now. Please try again in a moment.",
        )
    finally:
        if own_client:
            cli.close()

    if resp.status_code not in (200, 201, 202):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send OTP email. Please verify email address and try again.",
        )
    return True


MAX_BATCH_EMAIL_RECIPIENTS = 50


def _send_brevo_email(
    to_list: list[dict[str, str]],
    subject: str,
    html_body: str,
    text_body: str,
    *,
    client: Optional[httpx.Client] = None,
) -> bool:
    """Best-effort Brevo transactional email sender (never raises on failure)."""
    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    if not api_key or not to_list:
        return False

    sender_email, sender_name = _sender_config()
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": to_list,
        "subject": subject,
        "htmlContent": html_body,
        "textContent": text_body,
    }
    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    own_client = client is None
    cli = client or httpx.Client(timeout=10.0)
    try:
        resp = cli.post(BREVO_EMAIL_ENDPOINT, headers=headers, json=payload)
        if resp.status_code not in (200, 201, 202):
            print("BREVO_NOTIFY_FAILED", {"status": resp.status_code}, flush=True)
            return False
        return True
    except httpx.HTTPError:
        print("BREVO_NOTIFY_FAILED", {"error": "http_error"}, flush=True)
        return False
    finally:
        if own_client:
            cli.close()


def _wrap_notification_html(heading: str, safe_name: str, paragraphs: list[str], footer: str = "") -> str:
    body_html = "".join(
        f'<p style="color:#475569;font-size:14px;line-height:1.55;margin:0 0 12px;">{p}</p>' for p in paragraphs
    )
    footer_html = (
        f'<p style="color:#94a3b8;font-size:12px;margin-top:18px;border-top:1px solid #e2e8f0;padding-top:12px;">{footer}</p>'
        if footer
        else ""
    )
    return f"""
    <div style="font-family:Inter,Arial,sans-serif;max-width:540px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;background:#ffffff;">
      <p style="margin:0 0 6px;font-size:12px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:#1e3a8a;">Student Mission 2.0</p>
      <h2 style="margin:0 0 12px;color:#0f172a;font-size:20px;">{html.escape(heading)}</h2>
      <p style="color:#475569;font-size:14px;line-height:1.5;margin:0 0 12px;">Hello {safe_name},</p>
      {body_html}
      {footer_html}
    </div>
    """


def send_payment_status_email(
    to_email: str,
    student_name: str,
    mock_title: str,
    new_status: str,
    admin_note: str = "",
    client: Optional[httpx.Client] = None,
) -> bool:
    """Notify student when their mock test payment is approved or rejected."""
    approved = new_status == "approved"
    subject = (
        f"Payment Approved — {mock_title} Unlocked!"
        if approved
        else f"Payment Update — Action Needed for {mock_title}"
    )
    safe_name = html.escape((student_name or "Student").strip())
    safe_title = html.escape((mock_title or "Mock Test").strip())
    paragraphs = (
        [
            f"Your payment proof for <strong>{safe_title}</strong> has been <strong>approved</strong>.",
            "You now have <strong>unlimited attempts</strong> unlocked in your Student Portal.",
        ]
        if approved
        else [
            f"Your payment proof for <strong>{safe_title}</strong> could not be approved at this time.",
            "Please review the remark below and resubmit a valid payment screenshot/UTR in your Student Portal.",
        ]
    )
    if admin_note.strip():
        paragraphs.append(f"<strong>Admin Note:</strong> {html.escape(admin_note.strip())}")
    html_body = _wrap_notification_html(
        "Mock Test Payment Approved" if approved else "Mock Test Payment Rejected",
        safe_name,
        paragraphs,
        "Log in to the Student Portal at Student Mission 2.0 to continue.",
    )
    text_body = (
        f"Hello {student_name or 'Student'},\n\n"
        f"Your payment for '{mock_title}' has been {new_status}.\n"
        + (f"Admin Note: {admin_note.strip()}\n" if admin_note.strip() else "")
        + "\n— Student Mission 2.0"
    )
    return _send_brevo_email(
        [{"email": to_email, **({"name": student_name.strip()} if student_name.strip() else {})}],
        subject,
        html_body,
        text_body,
        client=client,
    )


def send_test_result_email(
    to_email: str,
    student_name: str,
    assessment_title: str,
    score: float,
    total_marks: float,
    correct_count: int,
    wrong_count: int,
    unanswered_count: int,
    client: Optional[httpx.Client] = None,
) -> bool:
    """Send instant test result summary after submission (best-effort)."""
    pct = round((score / total_marks) * 100, 1) if total_marks > 0 else 0.0
    attempted = correct_count + wrong_count
    accuracy = round((correct_count / attempted) * 100, 1) if attempted > 0 else 0.0
    safe_name = html.escape((student_name or "Student").strip())
    safe_title = html.escape((assessment_title or "Assessment").strip())
    subject = f"Test Scorecard: {assessment_title} — {score}/{total_marks} ({pct}%)"
    paragraphs = [
        f"Here is your score summary for <strong>{safe_title}</strong>:",
        (
            f'<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:14px;">'
            f'<strong>Score:</strong> {score} / {total_marks} ({pct}%)<br/>'
            f'<strong>Accuracy:</strong> {accuracy}%<br/>'
            f'<strong>Correct:</strong> {correct_count} &bull; '
            f'<strong>Wrong:</strong> {wrong_count} &bull; '
            f'<strong>Unanswered:</strong> {unanswered_count}'
            f'</div>'
        ),
        "Open your Student Portal to view full solutions, revise wrong answers, and print your scorecard.",
    ]
    html_body = _wrap_notification_html("Your Test Result Summary", safe_name, paragraphs, "Keep practicing! — Student Mission 2.0")
    text_body = (
        f"Hello {student_name or 'Student'},\n\n"
        f"Result for {assessment_title}:\n"
        f"Score: {score}/{total_marks} ({pct}%)\n"
        f"Accuracy: {accuracy}%\n"
        f"Correct: {correct_count}, Wrong: {wrong_count}, Unanswered: {unanswered_count}\n\n"
        "— Student Mission 2.0"
    )
    return _send_brevo_email(
        [{"email": to_email, **({"name": student_name.strip()} if student_name.strip() else {})}],
        subject,
        html_body,
        text_body,
        client=client,
    )


def send_doubt_reply_email(
    to_email: str,
    student_name: str,
    doubt_title: str,
    reply_preview: str,
    client: Optional[httpx.Client] = None,
) -> bool:
    """Notify student when faculty replies to their doubt."""
    safe_name = html.escape((student_name or "Student").strip())
    safe_title = html.escape((doubt_title or "Your Doubt").strip())
    snippet = (reply_preview or "").strip()[:300]
    safe_snippet = html.escape(snippet)
    subject = f"Faculty Reply on Your Doubt: {doubt_title[:60]}"
    paragraphs = [
        f"Faculty has replied to your doubt <strong>{safe_title}</strong>:",
        f'<div style="background:#f8fafc;border-left:4px solid #1e3a8a;padding:12px 14px;border-radius:6px;">{safe_snippet}</div>',
        "Visit the <strong>Ask Doubts</strong> tab in your Student Portal to view the full reply.",
    ]
    html_body = _wrap_notification_html("New Reply on Your Doubt", safe_name, paragraphs, "Student Mission 2.0 Doubt Desk")
    text_body = (
        f"Hello {student_name or 'Student'},\n\n"
        f"Faculty replied to your doubt '{doubt_title}':\n{snippet}\n\n"
        "— Student Mission 2.0"
    )
    return _send_brevo_email(
        [{"email": to_email, **({"name": student_name.strip()} if student_name.strip() else {})}],
        subject,
        html_body,
        text_body,
        client=client,
    )


def send_batch_alert_email(
    recipients: list[tuple[str, str]],
    item_kind: str,
    title: str,
    summary: str = "",
    client: Optional[httpx.Client] = None,
) -> int:
    """Send batch publication alerts (capped safely for Brevo free tier quota).

    Sends individual emails via BCC/single calls so student email addresses are never exposed to peers.
    """
    if not is_email_configured() or not recipients:
        return 0
    capped = recipients[:MAX_BATCH_EMAIL_RECIPIENTS]
    safe_kind = html.escape(item_kind)
    safe_title = html.escape(title.strip())
    safe_summary = html.escape((summary or "").strip()[:400])
    subject = f"New {item_kind} on Student Mission 2.0: {title.strip()[:70]}"

    sent = 0
    own_client = client is None
    cli = client or httpx.Client(timeout=10.0)
    try:
        for email, name in capped:
            if not email:
                continue
            safe_name = html.escape((name or "Student").strip())
            paragraphs = [
                f"A new <strong>{safe_kind}</strong> has been published for your batch: <strong>{safe_title}</strong>.",
            ]
            if safe_summary:
                paragraphs.append(safe_summary)
            paragraphs.append("Log in to your Student Portal to view the full update.")
            html_body = _wrap_notification_html(f"New {item_kind} Published", safe_name, paragraphs, "Student Mission 2.0")
            text_body = (
                f"Hello {name or 'Student'},\n\n"
                f"New {item_kind} published for your batch: {title.strip()}\n"
                + (f"{summary.strip()[:400]}\n" if summary.strip() else "")
                + "\nLog in to your Student Portal to view it.\n— Student Mission 2.0"
            )
            if _send_brevo_email(
                [{"email": email, **({"name": name.strip()} if name.strip() else {})}],
                subject,
                html_body,
                text_body,
                client=cli,
            ):
                sent += 1
    finally:
        if own_client:
            cli.close()
    return sent


def send_fee_reminder_email(
    to_email: str,
    student_name: str,
    month_label: str,
    title: str,
    amount_due: int,
    amount_paid: int,
    due_date: str = "",
    receipt_no: str = "",
    client: Optional[httpx.Client] = None,
) -> bool:
    """Send a polite tuition fee reminder or payment receipt email (best-effort)."""
    balance = max(0, int(amount_due) - int(amount_paid))
    paid = balance == 0
    safe_name = html.escape((student_name or "Student").strip())
    safe_title = html.escape((title or "Monthly Tuition Fee").strip())
    safe_month = html.escape((month_label or "").strip())
    safe_due = html.escape((due_date or "Soon").strip())
    safe_rcpt = html.escape((receipt_no or "").strip())

    if paid:
        subject = f"Fee Receipt ({receipt_no}) — {month_label} Paid | Student Mission 2.0"
        heading = "Tuition Fee Received — Thank You!"
        paragraphs = [
            f"We have received your payment for <strong>{safe_title} ({safe_month})</strong>.",
            (
                f'<div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:10px;padding:12px;">'
                f'<strong>Receipt No:</strong> {safe_rcpt}<br/>'
                f'<strong>Amount Paid:</strong> ₹{int(amount_paid)}<br/>'
                f'<strong>Status:</strong> PAID</div>'
            ),
            "You can download or print your official receipt anytime from the <strong>My Fees</strong> tab in your Student Portal.",
        ]
    else:
        subject = f"Fee Reminder: ₹{balance} Pending for {month_label} | Student Mission 2.0"
        heading = "Friendly Tuition Fee Reminder"
        paragraphs = [
            f"This is a gentle reminder regarding <strong>{safe_title} ({safe_month})</strong>.",
            (
                f'<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:12px;">'
                f'<strong>Total Fee:</strong> ₹{int(amount_due)}<br/>'
                f'<strong>Paid So Far:</strong> ₹{int(amount_paid)}<br/>'
                f'<strong>Pending Balance:</strong> ₹{balance}<br/>'
                f'<strong>Due Date:</strong> {safe_due}</div>'
            ),
            "Please contact the institute office or pay at your next class. Ignore this email if you have already paid.",
        ]
    html_body = _wrap_notification_html(heading, safe_name, paragraphs, "Student Mission 2.0 Accounts Desk")
    text_body = (
        f"Hello {student_name or 'Student'},\n\n"
        f"{title} ({month_label}) — Total: Rs.{amount_due}, Paid: Rs.{amount_paid}, Balance: Rs.{balance}.\n"
        + (f"Receipt No: {receipt_no}\n" if paid else f"Due Date: {due_date or 'Soon'}\n")
        + "\n— Student Mission 2.0"
    )
    return _send_brevo_email(
        [{"email": to_email, **({"name": student_name.strip()} if student_name.strip() else {})}],
        subject,
        html_body,
        text_body,
        client=client,
    )
