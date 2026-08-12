"""Persistent Chat transcript audit records and authorized media lookup."""

from __future__ import annotations

import json
from uuid import uuid4

from shared.db import Database, VoiceTranscriptRow, _utcnow
from shared.rag_store import Principal


class VoiceTranscriptStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        object_key: str,
        content_type: str,
        filename: str,
        transcript: str,
        segments: list[dict[str, object]],
        duration_ms: int,
        model: str | None,
        provider_request_id: str | None,
        session_id: str | None = None,
    ) -> dict[str, object]:
        row = VoiceTranscriptRow(
            id=str(uuid4()),
            tenant_id=tenant_id,
            principal_id=principal_id,
            session_id=session_id,
            object_key=object_key,
            content_type=content_type,
            filename=filename,
            transcript=transcript,
            segments_json=json.dumps(segments, ensure_ascii=False),
            duration_ms=duration_ms,
            model=model,
            provider_request_id=provider_request_id,
            created_at=_utcnow(),
        )
        async with self.db.session() as session:
            session.add(row)
            await session.commit()
        return self._as_dict(row)

    async def get_for_principal(
        self, principal: Principal, transcript_id: str
    ) -> dict[str, object] | None:
        async with self.db.session() as session:
            row = await session.get(VoiceTranscriptRow, transcript_id)
            if row is None or row.tenant_id != principal.tenant_id:
                return None
            return self._as_dict(row)

    @staticmethod
    def _as_dict(row: VoiceTranscriptRow) -> dict[str, object]:
        return {
            "transcript_id": row.id,
            "tenant_id": row.tenant_id,
            "principal_id": row.principal_id,
            "object_key": row.object_key,
            "content_type": row.content_type,
            "filename": row.filename,
            "text": row.transcript,
            "segments": json.loads(row.segments_json or "[]"),
            "duration_ms": row.duration_ms,
            "model": row.model,
            "provider_request_id": row.provider_request_id,
            "source_deleted": row.source_deleted,
        }
