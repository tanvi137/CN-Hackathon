import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException


logger = logging.getLogger("app.errors")


def _rollback_request_session(request: Request) -> None:
    session = getattr(request.state, "db", None)
    if session is not None:
        try:
            session.rollback()
        except Exception:
            # The original failure is more useful; the session is closed by its dependency.
            pass


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    legacy_detail: Any | None = None,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    content: dict[str, Any] = {"success": False, "error": error}
    # Preserve the existing FastAPI detail field for current API consumers.
    if legacy_detail is not None:
        content["detail"] = legacy_detail
    return JSONResponse(status_code=status_code, content=content, headers=headers)


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    safe_details = [
        {
            "location": [str(part) for part in item.get("loc", ())],
            "message": str(item.get("msg", "Invalid value.")),
            "type": str(item.get("type", "validation_error")),
        }
        for item in exc.errors()
    ]
    message = "Request validation failed."
    return _error_response(
        status_code=422,
        code="VALIDATION_ERROR",
        message=message,
        legacy_detail=safe_details,
        details=safe_details,
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    status_code = exc.status_code
    codes = {
        400: "BAD_REQUEST",
        401: "AUTHENTICATION_REQUIRED",
        403: "FORBIDDEN",
        404: "RESOURCE_NOT_FOUND",
        409: "RESOURCE_CONFLICT",
        429: "TOO_MANY_REQUESTS",
        422: "VALIDATION_ERROR",
        503: "SERVICE_UNAVAILABLE",
    }
    code = codes.get(status_code, f"HTTP_{status_code}")
    if status_code >= 500:
        # These are explicit, application-authored HTTP errors. Unexpected exceptions
        # are handled separately and always receive a generic response.
        detail = str(exc.detail) if exc.detail else "The request could not be completed."
        message = detail
    else:
        detail = exc.detail
        message = str(detail)
    if status_code == 401:
        logger.warning(
            "authentication_failure",
            extra={
                "event": "authentication_failure",
                "path": request.url.path,
                "request_id": getattr(request.state, "request_id", None),
            },
        )
    return _error_response(
        status_code=status_code,
        code=code,
        message=message,
        legacy_detail=detail,
        headers=exc.headers,
    )


async def integrity_exception_handler(request: Request, exc: IntegrityError) -> JSONResponse:
    _rollback_request_session(request)
    original = exc.orig
    original_args = getattr(original, "args", ())
    numeric_code = original_args[0] if original_args and isinstance(original_args[0], int) else None
    original_message = str(original).lower()
    conflict = numeric_code in {1062, 23505} or any(
        marker in original_message
        for marker in ("unique constraint", "duplicate entry")
    )
    status_code = 409 if conflict else 500
    code = "DATABASE_CONFLICT" if conflict else "DATABASE_INTEGRITY_ERROR"
    message = (
        "The request conflicts with existing data."
        if conflict
        else "A database operation could not be completed."
    )
    logger_method = logger.warning if conflict else logger.error
    logger_method(
        "database_integrity_failure",
        extra={
            "event": "database_integrity_failure",
            "exception_type": type(exc).__name__,
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    return _error_response(
        status_code=status_code,
        code=code,
        message=message,
        legacy_detail=message,
    )


async def database_exception_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    _rollback_request_session(request)
    logger.error(
        "database_operation_failed",
        extra={
            "event": "database_operation_failed",
            "exception_type": type(exc).__name__,
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    message = "The database is temporarily unavailable."
    return _error_response(
        status_code=503,
        code="DATABASE_UNAVAILABLE",
        message=message,
        legacy_detail=message,
    )


async def unexpected_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    _rollback_request_session(request)
    logger.error(
        "unexpected_server_error",
        extra={
            "event": "unexpected_server_error",
            "exception_type": type(exc).__name__,
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    message = "An unexpected server error occurred."
    return _error_response(
        status_code=500,
        code="INTERNAL_SERVER_ERROR",
        message=message,
        legacy_detail=message,
    )


def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(IntegrityError, integrity_exception_handler)
    app.add_exception_handler(SQLAlchemyError, database_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unexpected_exception_handler)
