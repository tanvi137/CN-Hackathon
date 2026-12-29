"""Vercel ASGI entry point. Production dependency checks remain enabled."""
import os

if os.environ.get("VERCEL") == "1":
    if os.environ.get("ENVIRONMENT") != "production":
        raise RuntimeError("Vercel API requires ENVIRONMENT=production.")
    os.environ["APP_PRODUCTION_LAUNCHER"] = "1"

from app.main import app
