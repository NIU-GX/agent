"""Agent 运行登记（run registry）：run 级状态机 + 度量；轨迹正文在 Langfuse。

状态机：running → succeeded | failed | awaiting_hitl。
终态写入幂等：已终态的行不被覆盖（恢复段由新 run 行记录）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import DateTime, Index, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base, Database
from shared.logging import get_logger

logger = get_logger(__name__)

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_AWAITING_HITL = "awaiting_hitl"

#: 终态集合；finish 对已终态行幂等跳过
FINALE_STATES = frozenset({STATUS_SUCCEEDED, STATUS_FAILED, STATUS_AWAITING_HITL})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AgentRunRow(Base):
    """一次 agent run 的一等登记：状态、步数、token 用量、压缩次数与终态。"""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_tenant_session_created", "tenant_id", "session_id", "created_at"),
        Index("ix_agent_runs_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    langfuse_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    strategy: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=STATUS_RUNNING)
    steps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    compactions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


def _row_to_dict(row: AgentRunRow) -> Dict[str, Any]:
    return {
        "run_id": row.id,
        "session_id": row.session_id,
        "trace_id": row.trace_id,
        "langfuse_url": row.langfuse_url,
        "strategy": row.strategy,
        "status": row.status,
        "steps": int(row.steps or 0),
        "prompt_tokens": int(row.prompt_tokens or 0),
        "completion_tokens": int(row.completion_tokens or 0),
        "compactions": int(row.compactions or 0),
        "error": row.error,
        "tenant_id": row.tenant_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "ended_at": row.ended_at.isoformat() if row.ended_at else None,
    }


class AgentRunStore:
    """run 登记读写；禁止写入工具轨迹正文（args/results 走 Langfuse）。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        *,
        run_id: str,
        session_id: str,
        strategy: Optional[str] = None,
        trace_id: Optional[str] = None,
        langfuse_url: Optional[str] = None,
        tenant_id: Optional[str] = None,
        status: str = STATUS_RUNNING,
    ) -> Dict[str, Any]:
        now = _utcnow()
        async with self.db.session() as session:
            row = await session.get(AgentRunRow, run_id)
            if row is None:
                row = AgentRunRow(
                    id=run_id,
                    session_id=session_id,
                    trace_id=trace_id,
                    langfuse_url=langfuse_url,
                    strategy=strategy,
                    status=status,
                    tenant_id=tenant_id,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                await session.commit()
                await session.refresh(row)
            return _row_to_dict(row)

    async def mark_running(self, run_id: str) -> Optional[Dict[str, Any]]:
        """置 running；终态行不回退。"""
        async with self.db.session() as session:
            row = await session.get(AgentRunRow, run_id)
            if row is None:
                return None
            if row.status not in FINALE_STATES:
                row.status = STATUS_RUNNING
                row.error = None
                row.ended_at = None
                row.updated_at = _utcnow()
                await session.commit()
                await session.refresh(row)
            return _row_to_dict(row)

    async def finish(
        self,
        run_id: str,
        status: str,
        *,
        steps: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        compactions: int = 0,
        error: Optional[str] = None,
        trace_id: Optional[str] = None,
        langfuse_url: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """写终态（幂等）：已终态行直接返回现状，不覆盖。"""
        async with self.db.session() as session:
            row = await session.get(AgentRunRow, run_id)
            if row is None:
                logger.warning("finish on missing run %s", run_id)
                return None
            if row.status in FINALE_STATES:
                return _row_to_dict(row)
            now = _utcnow()
            row.status = status
            row.steps = int(steps or 0)
            row.prompt_tokens = int(prompt_tokens or 0)
            row.completion_tokens = int(completion_tokens or 0)
            row.compactions = int(compactions or 0)
            if error is not None:
                row.error = str(error)[:2000]
            if trace_id is not None:
                row.trace_id = trace_id
            if langfuse_url is not None:
                row.langfuse_url = langfuse_url
            row.ended_at = now
            row.updated_at = now
            await session.commit()
            await session.refresh(row)
            return _row_to_dict(row)

    async def upsert(
        self,
        *,
        run_id: str,
        session_id: str,
        trace_id: Optional[str] = None,
        langfuse_url: Optional[str] = None,
        strategy: Optional[str] = None,
        status: str = STATUS_RUNNING,
        tenant_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """兼容旧指针写入路径：不存在则建，存在则补齐指针字段（不改终态）。"""
        async with self.db.session() as session:
            row = await session.get(AgentRunRow, run_id)
            if row is None:
                row = AgentRunRow(
                    id=run_id,
                    session_id=session_id,
                    trace_id=trace_id,
                    langfuse_url=langfuse_url,
                    strategy=strategy,
                    status=status,
                    tenant_id=tenant_id,
                )
                session.add(row)
            else:
                if trace_id is not None:
                    row.trace_id = trace_id
                if langfuse_url is not None:
                    row.langfuse_url = langfuse_url
                if strategy is not None:
                    row.strategy = strategy
                if tenant_id is not None:
                    row.tenant_id = tenant_id
                if row.status not in FINALE_STATES and status:
                    row.status = status
                row.updated_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return _row_to_dict(row)

    async def get(self, run_id: str) -> Optional[Dict[str, Any]]:
        async with self.db.session() as session:
            row = await session.get(AgentRunRow, run_id)
            return _row_to_dict(row) if row else None

    async def list_by_session(
        self,
        session_id: str,
        *,
        limit: int = 50,
        tenant_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        async with self.db.session() as session:
            stmt = (
                select(AgentRunRow)
                .where(AgentRunRow.session_id == session_id)
                .order_by(AgentRunRow.created_at.desc())
                .limit(limit)
            )
            if tenant_id:
                stmt = stmt.where(AgentRunRow.tenant_id == tenant_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [_row_to_dict(r) for r in rows]
