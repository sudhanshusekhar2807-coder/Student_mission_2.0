"""FastAPI application entrypoint for Student Mission 2.0."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.auth import is_production
from app.database import get_connection, init_db
from app.routes import admin, public, student

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


prod = is_production()
app = FastAPI(
    title="Student Mission 2.0",
    lifespan=lifespan,
    docs_url=None if prod else "/docs",
    redoc_url=None if prod else "/redoc",
    openapi_url=None if prod else "/openapi.json",
)

allowed_origins = [
    o.strip() for o in os.environ.get("SM_ALLOWED_ORIGINS", "").split(",") if o.strip()
]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _apply_security_headers(response: JSONResponse, path: str) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' https://va.vercel-scripts.com https://challenges.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; frame-src 'self' https://challenges.cloudflare.com; "
        "connect-src 'self' https://va.vercel-scripts.com https://challenges.cloudflare.com; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self'",
    )
    if prod:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    # CSRF defense-in-depth: reject cross-origin state-changing API calls
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin", "").strip()
        if origin:
            origin_netloc = urlparse(origin).netloc.lower()
            allowed_hosts = {request.url.netloc.lower(), request.headers.get("host", "").lower()}
            allowed_hosts.update(urlparse(o).netloc.lower() for o in allowed_origins)
            if origin_netloc and origin_netloc not in allowed_hosts:
                blocked = JSONResponse({"detail": "Cross-origin request blocked."}, status_code=403)
                _apply_security_headers(blocked, request.url.path)
                return blocked

    response = await call_next(request)
    _apply_security_headers(response, request.url.path)
    return response


app.include_router(public.router)
app.include_router(admin.router)
app.include_router(student.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/health")
def health_check() -> JSONResponse:
    """Health check endpoint verifying database connectivity."""
    try:
        conn = get_connection()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
    except Exception:
        return JSONResponse({"status": "error"}, status_code=503)
    return JSONResponse({"status": "ok"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "assets" / "logo-mark.png", media_type="image/png")


@app.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/")
def serve_home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/student")
def serve_student_portal() -> FileResponse:
    return FileResponse(STATIC_DIR / "student.html")


@app.get("/admin")
def serve_admin_panel() -> FileResponse:
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/privacy")
def serve_privacy_policy() -> FileResponse:
    return FileResponse(STATIC_DIR / "privacy.html")


@app.get("/terms")
def serve_terms() -> FileResponse:
    return FileResponse(STATIC_DIR / "terms.html")


@app.get("/scholarship")
def serve_scholarship_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "scholarship.html")


@app.get("/verify")
@app.get("/verify/{code}")
def serve_verify_page(code: str = "") -> FileResponse:
    return FileResponse(STATIC_DIR / "verify.html")
