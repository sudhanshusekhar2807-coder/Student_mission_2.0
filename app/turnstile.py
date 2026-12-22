"""Cloudflare Turnstile server-side verification helper."""

from __future__ import annotations

import os
from typing import Optional

import httpx
from fastapi import HTTPException, status

from app.auth import is_production

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def get_turnstile_sitekey() -> str:
    """Return configured public Turnstile sitekey (empty when disabled)."""
    return os.environ.get("TURNSTILE_SITE_KEY", "").strip()


def get_turnstile_secret() -> str:
    """Return configured Turnstile secret key (empty when disabled)."""
    return os.environ.get("TURNSTILE_SECRET", "").strip()


def get_turnstile_hostnames() -> set[str]:
    """Return allowed frontend hostnames for Turnstile verification."""
    raw = os.environ.get("TURNSTILE_HOSTNAMES", "")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def is_turnstile_enabled() -> bool:
    """Return True when Turnstile should be enforced on requests."""
    return bool(get_turnstile_secret() and get_turnstile_sitekey())


def verify_turnstile_token(
    token: Optional[str],
    expected_action: str,
    remote_ip: str = "",
    client: Optional[httpx.Client] = None,
) -> None:
    """Verify a Turnstile response token via Cloudflare Siteverify.

    Validates success === True, exact expected_action, and approved frontend hostname.
    Fails closed (403) on any missing token, mismatch, network failure, or invalid response.
    """
    secret = get_turnstile_secret()
    if not secret:
        if is_production() and get_turnstile_sitekey():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Bot verification is misconfigured. Please contact the administrator.",
            )
        return

    expected_hostnames = get_turnstile_hostnames()
    if not isinstance(token, str) or not (1 <= len(token.strip()) <= 2048) or not expected_hostnames:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please complete the Cloudflare verification check and try again.",
        )

    payload = {
        "secret": secret,
        "response": token.strip(),
    }
    if remote_ip:
        payload["remoteip"] = remote_ip

    own_client = client is None
    cli = client or httpx.Client(timeout=10.0)
    try:
        resp = cli.post(
            SITEVERIFY_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=payload,
        )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bot verification failed. Please retry.",
            )
        result = resp.json()
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bot verification service unavailable. Please try again.",
        )
    finally:
        if own_client:
            cli.close()

    hostname = str(result.get("hostname") or "").strip().lower()
    actual_action = result.get("action")
    error_codes = result.get("error-codes") or []
    if (
        result.get("success") is not True
        or actual_action != expected_action
        or hostname not in expected_hostnames
    ):
        # Safe diagnostic log: never logs secret or user token
        print(
            "TURNSTILE_VERIFY_FAILED",
            {
                "success": result.get("success"),
                "error_codes": error_codes,
                "expected_action": expected_action,
                "actual_action": actual_action,
                "hostname": hostname,
                "allowed_hostnames": sorted(expected_hostnames),
            },
            flush=True,
        )
        if "invalid-input-secret" in error_codes or "missing-input-secret" in error_codes:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Turnstile secret key configuration error. Please check TURNSTILE_SECRET in Vercel.",
            )
        if "timeout-or-duplicate" in error_codes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Verification expired or already used. Please complete the check again.",
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bot verification failed. Please refresh the check and try again.",
        )
