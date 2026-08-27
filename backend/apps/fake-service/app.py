"""Local deterministic HTTP service used by platform contract deployments."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from fastapi import FastAPI, HTTPException

app = FastAPI(title="Agent Platform Fake Service")
records: dict[str, dict[str, Any]] = {}
versions: dict[str, int] = {}
idempotent: dict[str, dict[str, Any]] = {}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/records/{record_id}")
async def get_record(record_id: str) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "value": deepcopy(records.get(record_id, {})),
        "version": versions.get(record_id, 0),
    }


@app.put("/records/{record_id}")
async def put_record(record_id: str, body: dict[str, Any]) -> dict[str, Any]:
    key = str(body.pop("idempotency_key", ""))
    if key and key in idempotent:
        return deepcopy(idempotent[key])
    expected = body.pop("expected_version", None)
    current = versions.get(record_id, 0)
    if expected is not None and int(expected) != current:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "version_conflict", "version": current},
        )
    records[record_id] = deepcopy(body)
    versions[record_id] = current + 1
    result = {"record_id": record_id, "value": deepcopy(body), "version": versions[record_id]}
    if key:
        idempotent[key] = deepcopy(result)
    return result
