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
