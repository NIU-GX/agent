"""评测案例库：线上 badcase 归集 → 标注回流离线数据集。

候选案例来自三类触发：用户负反馈、重排最高分低于阈值、（可选）faithfulness 低分。
同租户+知识库+问题在去重窗口内不重复归集；标注通过后成为离线数据集的
DB 部分，行格式与 rag_qa.jsonl 兼容并携带溯源元数据。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, Float, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.config import settings
from shared.db import Base, Database, _utcnow


class EvalCaseCandidateRow(Base):
    __tablename__ = "eval_case_candidates"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    kb_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_hash: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(32), default="feedback")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    top_score: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    golden_chunks_json: Mapped[str] = mapped_column(Text, default="[]")
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


def question_hash(question: str) -> str:
    """问题指纹：仅保留字母/数字/中日韩字符，忽略空白与标点全半角差异。"""
    tokens = re.findall(r"[\w一-鿿]+", str(question).lower(), flags=re.UNICODE)
    return hashlib.sha256("".join(tokens).encode("utf-8")).hexdigest()


def _row_to_dict(row: EvalCaseCandidateRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "kb_id": row.kb_id,
        "question": row.question,
        "source": row.source,
        "status": row.status,
        "top_score": row.top_score,
        "reason": row.reason,
        "session_id": row.session_id,
        "trace_id": row.trace_id,
        "run_id": row.run_id,
        "golden_chunks": json.loads(row.golden_chunks_json or "[]"),
        "reviewed_by": row.reviewed_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class EvalCaseStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add_candidate(
        self,
        *,
        tenant_id: str,
        question: str,
        source: str,
        kb_id: str | None = None,
        top_score: float = 0.0,
        reason: str = "",
        session_id: str | None = None,
        trace_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any] | None:
        """归集候选；窗口期内同题同库去重（返回 None 表示已存在未重复归集）。"""
        digest = question_hash(question)
        cutoff = _utcnow() - timedelta(hours=settings.rag_badcase_dedup_hours)
        async with self.db.session() as session:
            recent = (
                await session.execute(
                    select(EvalCaseCandidateRow).where(
                        EvalCaseCandidateRow.tenant_id == tenant_id,
                        EvalCaseCandidateRow.question_hash == digest,
                        EvalCaseCandidateRow.created_at > cutoff,
                    )
                )
            ).scalar_one_or_none()
            if recent is not None:
                return None
            row = EvalCaseCandidateRow(
                id=str(uuid4()),
                tenant_id=tenant_id,
                kb_id=kb_id,
                question=question,
                question_hash=digest,
                source=source,
                top_score=top_score,
                reason=reason[:2000],
                session_id=session_id,
                trace_id=trace_id,
                run_id=run_id,
            )
            session.add(row)
            await session.commit()
            return _row_to_dict(row)

    async def list_cases(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(EvalCaseCandidateRow).order_by(EvalCaseCandidateRow.created_at.desc())
            if status:
                stmt = stmt.where(EvalCaseCandidateRow.status == status)
            rows = (await session.execute(stmt.limit(min(max(limit, 1), 500)))).scalars().all()
            return [_row_to_dict(row) for row in rows]

    async def review_case(
        self,
        case_id: str,
        *,
        approve: bool,
        golden_chunks: list[str] | None = None,
        reviewed_by: str | None = None,
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(EvalCaseCandidateRow, case_id, with_for_update=True)
            if row is None:
                return None
            if approve:
                row.status = "approved"
                if golden_chunks:
                    row.golden_chunks_json = json.dumps(golden_chunks, ensure_ascii=False)
            else:
                row.status = "rejected"
            row.reviewed_by = reviewed_by
            row.updated_at = _utcnow()
            await session.commit()
            return _row_to_dict(row)

    async def approved_dataset_rows(self, limit: int = 500) -> list[dict[str, Any]]:
        """已批准案例 → 离线数据集行（兼容 JSONL schema + 溯源字段）。"""
        cases = await self.list_cases(status="approved", limit=limit)
        return [
            {
                "question": case["question"],
                "golden_doc_ids": [],
                "golden_chunks": case["golden_chunks"],
                "query_variants": [],
                "provenance": {
                    "source": case["source"],
                    "trace_id": case["trace_id"],
                    "run_id": case["run_id"],
                    "session_id": case["session_id"],
                    "reviewed_by": case["reviewed_by"],
                    "candidate_id": case["id"],
                },
            }
            for case in cases
            if case["golden_chunks"]
        ]
