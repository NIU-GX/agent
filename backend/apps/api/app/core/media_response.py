"""Private object bytes exposed through authorization-aware HTTP Range responses."""

from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import Response


def media_response(request: Request, raw: bytes, content_type: str) -> Response:
    total = len(raw)
    range_header = request.headers.get("range")
    base_headers = {"Accept-Ranges": "bytes"}
    if not range_header:
        return Response(content=raw, media_type=content_type, headers=base_headers)
    if not range_header.startswith("bytes="):
        raise HTTPException(status_code=416, detail="invalid media range")
    try:
        start_s, end_s = range_header.removeprefix("bytes=").split("-", 1)
        start = int(start_s) if start_s else max(total - int(end_s), 0)
        end = int(end_s) if end_s else total - 1
    except ValueError as exc:
        raise HTTPException(status_code=416, detail="invalid media range") from exc
    if start < 0 or end < start or start >= total:
        raise HTTPException(status_code=416, detail="media range not satisfiable")
    end = min(end, total - 1)
    return Response(
        content=raw[start : end + 1],
        media_type=content_type,
        status_code=206,
        headers={
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{total}",
            "Content-Length": str(end - start + 1),
        },
    )
