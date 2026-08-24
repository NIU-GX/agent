"""会话与消息存储：多轮对话历史的服务端事实源。

user 消息在 /chat/stream 收到请求时落库，assistant 回答在 final 事件后落库；
中途失败仅保留 user 消息。前端历史面板以本存储为权威来源。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, String, Text, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base, Database, _utcnow

_TITLE_MAX_CHARS = 26


def derive_title(question: str) -> str:
    """首问截断为会话标题（与前端旧规则一致）。"""
    compact = " ".join(str(question).split())
    if len(compact) > _TITLE_MAX_CHARS:
        return f"{compact[:_TITLE_MAX_CHARS]}..."
    return compact or "新对话"


class ChatSessionRow(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    principal_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="新对话")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


def _session_to_dict(row: ChatSessionRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _message_to_dict(row: ChatMessageRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "role": row.role,
        "content": row.content,
        "run_id": row.run_id,
        "trace_id": row.trace_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class ChatSessionStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def _owned_row(
        self, session, session_id: str, *, tenant_id: str, principal_id: str, is_admin: bool
    ) -> ChatSessionRow | None:
        """按租户/归属校验后取会话行；非 admin 只能访问自己的会话。"""
        row = await session.get(ChatSessionRow, session_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        if not is_admin and row.principal_id != principal_id:
            return None
        return row

    async def check_access(
        self, session_id: str, *, tenant_id: str, principal_id: str, is_admin: bool
    ) -> bool:
        """客户端自带 session_id 时校验归属，防止跨主体注入消息。"""
        async with self.db.session() as session:
            return (
                await self._owned_row(
                    session,
                    session_id,
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    is_admin=is_admin,
                )
                is not None
            )

    async def exists(self, session_id: str) -> bool:
        async with self.db.session() as session:
            return await session.get(ChatSessionRow, session_id) is not None

    async def ensure_session(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        title: str | None = None,
    ) -> None:
        """幂等创建会话（stream 路径下 session 可能已存在）。"""
        async with self.db.session() as session:
            existing = await session.get(ChatSessionRow, session_id)
            if existing is not None:
                return
            session.add(
                ChatSessionRow(
                    id=session_id,
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    title=(title or "新对话")[:256],
                )
            )
            await session.commit()

    async def add_message(
        self,
        session_id: str,
        *,
        role: str,
        content: str,
        run_id: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any] | None:
        """追加消息并刷新会话时间戳；首条 user 消息回填默认标题。"""
        if role not in {"user", "assistant"}:
            raise ValueError(f"invalid message role: {role}")
        async with self.db.session() as session:
            row = await session.get(ChatSessionRow, session_id)
            if row is None:
                return None
            message = ChatMessageRow(
                id=str(uuid4()),
                session_id=session_id,
                role=role,
                content=content,
                run_id=run_id,
                trace_id=trace_id,
                created_at=_utcnow(),
            )
            session.add(message)
            row.updated_at = message.created_at
            if role == "user" and row.title == "新对话":
                row.title = derive_title(content)
            await session.commit()
            return _message_to_dict(message)

    async def list_sessions(
        self, *, tenant_id: str, principal_id: str, is_admin: bool, limit: int = 100
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(ChatSessionRow).where(ChatSessionRow.tenant_id == tenant_id)
            if not is_admin:
                stmt = stmt.where(ChatSessionRow.principal_id == principal_id)
            rows = (
                await session.execute(
                    stmt.order_by(ChatSessionRow.updated_at.desc()).limit(min(max(limit, 1), 500))
                )
            ).scalars()
            return [_session_to_dict(row) for row in rows]

    async def list_messages(
        self, session_id: str, *, tenant_id: str, principal_id: str, is_admin: bool
    ) -> list[dict[str, Any]] | None:
        async with self.db.session() as session:
            owner = await self._owned_row(
                session, session_id, tenant_id=tenant_id, principal_id=principal_id, is_admin=is_admin
            )
            if owner is None:
                return None
            rows = (
                await session.execute(
                    select(ChatMessageRow)
                    .where(ChatMessageRow.session_id == session_id)
                    .order_by(ChatMessageRow.created_at, ChatMessageRow.id)
                )
            ).scalars()
            return [_message_to_dict(row) for row in rows]

    async def rename_session(
        self, session_id: str, *, title: str, tenant_id: str, principal_id: str, is_admin: bool
    ) -> dict[str, Any] | None:
        clean = " ".join(str(title).split())[:256]
        if not clean:
            return None
        async with self.db.session() as session:
            row = await self._owned_row(
                session, session_id, tenant_id=tenant_id, principal_id=principal_id, is_admin=is_admin
            )
            if row is None:
                return None
            row.title = clean
            row.updated_at = _utcnow()
            await session.commit()
            return _session_to_dict(row)

    async def delete_session(
        self, session_id: str, *, tenant_id: str, principal_id: str, is_admin: bool
    ) -> bool:
        async with self.db.session() as session:
            row = await self._owned_row(
                session, session_id, tenant_id=tenant_id, principal_id=principal_id, is_admin=is_admin
            )
            if row is None:
                return False
            await session.execute(delete(ChatMessageRow).where(ChatMessageRow.session_id == session_id))
            await session.delete(row)
            await session.commit()
            return True
