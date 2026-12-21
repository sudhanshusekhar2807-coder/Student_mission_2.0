"""Unified file storage layer: Supabase Storage (production/Vercel) or local disk (development/tests)."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from typing import Optional

import httpx
from fastapi import HTTPException, status

BASE_DIR = Path(__file__).resolve().parent.parent
_ENSURED_BUCKETS: set[tuple[str, str]] = set()


def get_upload_root() -> Path:
    """Return configured local upload root directory."""
    return Path(os.environ.get("SM_UPLOAD_DIR", str(BASE_DIR / "uploads")))


def is_supabase_storage_enabled() -> bool:
    """Return True when Supabase URL and Service Role Key are configured."""
    return bool(
        os.environ.get("SUPABASE_URL", "").strip()
        and os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    )


def _supabase_config() -> tuple[str, str, str]:
    url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()
    bucket = os.environ.get("SM_SUPABASE_BUCKET", "student-mission").strip() or "student-mission"
    return url, key, bucket


def _supabase_headers(key: str, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {key}",
        "apikey": key,
    }
    if extra:
        headers.update(extra)
    return headers


def ensure_supabase_bucket(client: Optional[httpx.Client] = None) -> None:
    """Create the private Supabase Storage bucket if it does not already exist."""
    url, key, bucket = _supabase_config()
    cache_key = (url, bucket)
    if cache_key in _ENSURED_BUCKETS:
        return

    own_client = client is None
    cli = client or httpx.Client(timeout=15.0)
    try:
        resp = cli.post(
            f"{url}/storage/v1/bucket",
            headers=_supabase_headers(key, {"Content-Type": "application/json"}),
            json={"id": bucket, "name": bucket, "public": False},
        )
        if resp.status_code in (200, 201, 409) or (
            resp.status_code == 400 and "already exists" in resp.text.lower()
        ):
            _ENSURED_BUCKETS.add(cache_key)
        else:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Supabase Storage bucket setup failed ({resp.status_code}).",
            )
    finally:
        if own_client:
            cli.close()


def put_bytes(
    relative_path: str,
    data: bytes,
    content_type: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> None:
    """Store bytes in Supabase Storage (when enabled) or local upload root."""
    rel = relative_path.lstrip("/").replace("\\", "/")
    mime = content_type or mimetypes.guess_type(rel)[0] or "application/octet-stream"

    if is_supabase_storage_enabled():
        url, key, bucket = _supabase_config()
        ensure_supabase_bucket(client=client)
        own_client = client is None
        cli = client or httpx.Client(timeout=30.0)
        try:
            resp = cli.post(
                f"{url}/storage/v1/object/{bucket}/{rel}",
                headers=_supabase_headers(key, {"Content-Type": mime, "x-upsert": "true"}),
                content=data,
            )
            if resp.status_code not in (200, 201):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Supabase Storage upload failed ({resp.status_code}).",
                )
        finally:
            if own_client:
                cli.close()
        return

    root = get_upload_root().resolve()
    dest = (root / rel).resolve()
    if not dest.is_relative_to(root):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid upload path.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)


def get_bytes(
    relative_path: str,
    client: Optional[httpx.Client] = None,
) -> tuple[bytes, str]:
    """Retrieve file bytes and media type from Supabase Storage or local disk."""
    if not relative_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    rel = relative_path.lstrip("/").replace("\\", "/")
    guessed_mime = mimetypes.guess_type(rel)[0] or "application/octet-stream"

    if is_supabase_storage_enabled():
        url, key, bucket = _supabase_config()
        own_client = client is None
        cli = client or httpx.Client(timeout=30.0)
        try:
            resp = cli.get(
                f"{url}/storage/v1/object/{bucket}/{rel}",
                headers=_supabase_headers(key),
            )
            if resp.status_code in (400, 404):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
            if resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Supabase Storage fetch failed ({resp.status_code}).",
                )
            ct = resp.headers.get("content-type") or guessed_mime
            return resp.content, ct
        finally:
            if own_client:
                cli.close()

    root = get_upload_root().resolve()
    candidate = (root / rel).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    return candidate.read_bytes(), guessed_mime


def delete_bytes(
    relative_path: str,
    client: Optional[httpx.Client] = None,
) -> None:
    """Best-effort delete of a stored object from Supabase Storage or local disk."""
    if not relative_path:
        return
    rel = relative_path.lstrip("/").replace("\\", "/")

    if is_supabase_storage_enabled():
        url, key, bucket = _supabase_config()
        own_client = client is None
        cli = client or httpx.Client(timeout=15.0)
        try:
            cli.delete(
                f"{url}/storage/v1/object/{bucket}/{rel}",
                headers=_supabase_headers(key),
            )
        except httpx.HTTPError:
            pass
        finally:
            if own_client:
                cli.close()
        return

    try:
        root = get_upload_root().resolve()
        candidate = (root / rel).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            candidate.unlink()
    except OSError:
        pass
