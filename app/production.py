"""Production-only Uvicorn entry point; intentionally never enables reload."""

import logging
import os

from app.config import settings
from app.observability import configure_logging


def main() -> None:
    if settings.ENVIRONMENT.lower() != "production":
        raise SystemExit("Production startup requires ENVIRONMENT=production.")

    # The ASGI lifespan also checks this marker, so importing app.main directly
    # cannot accidentally run production without the guarded launcher.
    os.environ["APP_PRODUCTION_LAUNCHER"] = "1"

    import uvicorn

    configure_logging()
    logging.getLogger("app.production").info(
        "starting production server",
        extra={"event": "production_server_starting"},
    )
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
        reload=False,
        workers=1,
    )


if __name__ == "__main__":
    main()
