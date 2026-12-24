from fastapi import Response


def set_pagination_headers(response: Response, *, total: int, limit: int, offset: int) -> None:
    """Expose page details in headers while keeping existing array payloads intact."""
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Page-Limit"] = str(limit)
    response.headers["X-Page-Offset"] = str(offset)
