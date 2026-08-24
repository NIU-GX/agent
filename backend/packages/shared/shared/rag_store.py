"""生产 RAG 元数据、授权、Outbox 与可恢复阶段状态机。"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint, case, func, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.config import settings
from shared.db import Base, Database, DocumentRow, _utcnow
from shared.schemas import DocumentStatus, RagErrorCode, RagStage


class TenantRow(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class KnowledgeBaseRow(Base):
    __tablename__ = "knowledge_bases"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active")
    media_publish_mode: Mapped[str] = mapped_column(String(16), default="auto")
    embedding_version: Mapped[str] = mapped_column(String(64), default="default")
    embedding_target_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ApiPrincipalRow(Base):
    __tablename__ = "api_principals"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(32), default="reader")
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class KnowledgeBaseMembershipRow(Base):
    __tablename__ = "knowledge_base_memberships"
    __table_args__ = (UniqueConstraint("principal_id", "kb_id", name="uq_kb_membership"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    principal_id: Mapped[str] = mapped_column(String(64), index=True)
    kb_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(32), default="reader")


class DocumentVersionRow(Base):
    __tablename__ = "document_versions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    kb_id: Mapped[str] = mapped_column(String(64), index=True)
    blob_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="uploaded")
    active: Mapped[bool] = mapped_column(default=False, index=True)
    clone_of_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IngestStageRunRow(Base):
    __tablename__ = "ingest_stage_runs"
    __table_args__ = (UniqueConstraint("document_version_id", "stage", name="uq_version_stage"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), index=True)
    document_version_id: Mapped[str] = mapped_column(String(64), index=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    payload_ref: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    lease_until: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # --- V2 阶段产物：统计 / 血缘 / 耗时 / 错误分类 ---
    stats_json: Mapped[str] = mapped_column(Text, default="{}")
    prev_payload_ref: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class OutboxEventRow(Base):
    __tablename__ = "outbox_events"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    topic: Mapped[str] = mapped_column(String(128), index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)
    published_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ParentChunkRow(Base):
    __tablename__ = "parent_chunks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_version_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(512), default="")


def hash_api_key(value: str) -> str:
    return hashlib.sha256(f"{settings.api_key_pepper}:{value}".encode()).hexdigest()


class Principal:
    def __init__(self, *, id: str, tenant_id: str, role: str, kb_ids: set[str]) -> None:
        self.id = id
        self.tenant_id = tenant_id
        self.role = role
        self.kb_ids = kb_ids

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class ProductionRagStore:
    """授权和入库状态仅在此层改变，保证跨 API/worker 一致。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def bootstrap_legacy(self) -> None:
        """平滑迁移：仅在尚无 principal 时创建 legacy tenant/KB/admin。"""
        async with self.db.session() as session:
            tenant = await session.get(TenantRow, settings.legacy_tenant_id)
            if tenant is None:
                session.add(TenantRow(id=settings.legacy_tenant_id, name="Legacy tenant"))
            kb = await session.get(KnowledgeBaseRow, settings.legacy_knowledge_base_id)
            if kb is None:
                session.add(
                    KnowledgeBaseRow(
                        id=settings.legacy_knowledge_base_id,
                        tenant_id=settings.legacy_tenant_id,
                        name="Legacy knowledge base",
                    )
                )
            key_hash = hash_api_key(settings.app_api_key)
            principal = (
                await session.execute(
                    select(ApiPrincipalRow).where(ApiPrincipalRow.key_hash == key_hash)
                )
            ).scalar_one_or_none()
            if principal is None:
                principal = ApiPrincipalRow(
                    id="bootstrap-admin",
                    tenant_id=settings.legacy_tenant_id,
                    key_hash=key_hash,
                    role="admin",
                )
                session.add(principal)
                session.add(
                    KnowledgeBaseMembershipRow(
                        principal_id=principal.id,
                        kb_id=settings.legacy_knowledge_base_id,
                        role="admin",
                    )
                )
            await session.commit()

    async def authenticate(self, api_key: str) -> Principal | None:
        digest = hash_api_key(api_key)
        async with self.db.session() as session:
            principal = (
                await session.execute(
                    select(ApiPrincipalRow).where(
                        ApiPrincipalRow.key_hash == digest, ApiPrincipalRow.enabled.is_(True)
                    )
                )
            ).scalar_one_or_none()
            if principal is None or not hmac.compare_digest(principal.key_hash, digest):
                return None
            memberships = await session.execute(
                select(KnowledgeBaseMembershipRow.kb_id).where(
                    KnowledgeBaseMembershipRow.principal_id == principal.id
                )
            )
            return Principal(
                id=principal.id,
                tenant_id=principal.tenant_id,
                role=principal.role,
                kb_ids=set(memberships.scalars().all()),
            )

    async def create_knowledge_base(
        self, principal: Principal, name: str, media_publish_mode: str = "auto"
    ) -> dict[str, str]:
        if not principal.is_admin:
            raise PermissionError("knowledge base creation requires admin")
        row = KnowledgeBaseRow(
            id=str(uuid4()),
            tenant_id=principal.tenant_id,
            name=name,
            media_publish_mode=media_publish_mode,
        )
        async with self.db.session() as session:
            session.add(row)
            session.add(
                KnowledgeBaseMembershipRow(principal_id=principal.id, kb_id=row.id, role="admin")
            )
            await session.commit()
        return {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "name": row.name,
            "status": row.status,
            "media_publish_mode": row.media_publish_mode,
        }

    async def update_knowledge_base(
        self, principal: Principal, kb_id: str, name: str, media_publish_mode: str = "auto"
    ) -> dict[str, str]:
        if not principal.is_admin:
            raise PermissionError("knowledge base update requires admin")
        async with self.db.session() as session:
            row = await session.get(KnowledgeBaseRow, kb_id, with_for_update=True)
            if row is None or row.tenant_id != principal.tenant_id:
                raise PermissionError("knowledge base access denied")
            row.name = name
            row.media_publish_mode = media_publish_mode
            await session.commit()
            return {
                "id": row.id,
                "tenant_id": row.tenant_id,
                "name": row.name,
                "status": row.status,
                "media_publish_mode": row.media_publish_mode,
            }

    async def archive_knowledge_base(self, principal: Principal, kb_id: str) -> None:
        if not principal.is_admin:
            raise PermissionError("knowledge base deletion requires admin")
        async with self.db.session() as session:
            row = await session.get(KnowledgeBaseRow, kb_id, with_for_update=True)
            if row is None or row.tenant_id != principal.tenant_id:
                raise PermissionError("knowledge base access denied")
            row.status = "archived"
            await session.commit()

    async def list_knowledge_bases(self, principal: Principal) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(KnowledgeBaseRow).where(KnowledgeBaseRow.tenant_id == principal.tenant_id)
            if not principal.is_admin:
                stmt = stmt.where(KnowledgeBaseRow.id.in_(principal.kb_ids or {"__none__"}))
            rows = (await session.execute(stmt.order_by(KnowledgeBaseRow.name))).scalars().all()
            kb_ids = [row.id for row in rows]

            stats: dict[str, dict[str, Any]] = {}
            sizes: dict[str, int] = {}
            if kb_ids:
                agg_stmt = (
                    select(
                        DocumentVersionRow.kb_id,
                        func.count(DocumentVersionRow.id),
                        func.max(DocumentVersionRow.created_at),
                        func.sum(
                            case(
                                (DocumentVersionRow.status.notin_((DocumentStatus.READY.value, "failed")), 1),
                                else_=0,
                            )
                        ),
                    )
                    .where(
                        DocumentVersionRow.tenant_id == principal.tenant_id,
                        DocumentVersionRow.kb_id.in_(kb_ids),
                        DocumentVersionRow.active.is_(True),
                    )
                    .group_by(DocumentVersionRow.kb_id)
                )
                for kb_id, count, updated_at, processing in await session.execute(agg_stmt):
                    stats[kb_id] = {
                        "document_count": count or 0,
                        "updated_at": updated_at.isoformat() if updated_at else None,
                        "processing": int(processing or 0),
                    }

                # 源文件大小：每 version 取 parse 阶段记录一次（uq_version_stage 保证唯一）
                size_stmt = (
                    select(
                        DocumentVersionRow.kb_id,
                        func.sum(IngestStageRunRow.source_size_bytes),
                    )
                    .join(
                        IngestStageRunRow,
                        IngestStageRunRow.document_version_id == DocumentVersionRow.id,
                    )
                    .where(
                        DocumentVersionRow.tenant_id == principal.tenant_id,
                        DocumentVersionRow.kb_id.in_(kb_ids),
                        IngestStageRunRow.stage == RagStage.PARSE.value,
                    )
                    .group_by(DocumentVersionRow.kb_id)
                )
                for kb_id, total in await session.execute(size_stmt):
                    sizes[kb_id] = int(total or 0)

            return [
                {
                    "id": row.id,
                    "tenant_id": row.tenant_id,
                    "name": row.name,
                    "status": row.status,
                    "media_publish_mode": row.media_publish_mode,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    **stats.get(row.id, {"document_count": 0, "updated_at": None, "processing": 0}),
                    "total_bytes": sizes.get(row.id, 0),
                }
                for row in rows
            ]

    async def active_version_ids(self, tenant_id: str, kb_ids: set[str]) -> set[str]:
        if not kb_ids:
            return set()
        async with self.db.session() as session:
            rows = await session.execute(
                select(DocumentVersionRow.id).where(
                    DocumentVersionRow.tenant_id == tenant_id,
                    DocumentVersionRow.kb_id.in_(kb_ids),
                    DocumentVersionRow.active.is_(True),
                    DocumentVersionRow.status == DocumentStatus.READY.value,
                )
            )
            return set(rows.scalars().all())

    async def list_documents_for_scope(
        self, principal: Principal, kb_ids: set[str]
    ) -> list[dict[str, Any]]:
        permitted = kb_ids if principal.is_admin else kb_ids & principal.kb_ids
        if not permitted:
            return []
        async with self.db.session() as session:
            rows = await session.execute(
                select(DocumentVersionRow, DocumentRow)
                .join(DocumentRow, DocumentVersionRow.document_id == DocumentRow.id)
                .where(
                    DocumentVersionRow.tenant_id == principal.tenant_id,
                    DocumentVersionRow.kb_id.in_(permitted),
                    DocumentVersionRow.active.is_(True),
                )
                .order_by(DocumentVersionRow.created_at.desc())
            )
            pairs = [(version, doc) for version, doc in rows]
            items = [
                {
                    "id": doc.id,
                    "version_id": version.id,
                    "kb_id": version.kb_id,
                    "filename": doc.filename,
                    "status": version.status,
                    "chunk_count": doc.chunk_count,
                    "error_message": doc.error_message,
                    "created_at": doc.created_at.isoformat(),
                }
                for version, doc in pairs
            ]
            # 批量补阶段运行信息：列表层直接可见失败摘要（避免 N+1）
            version_ids = [item["version_id"] for item in items]
            if version_ids:
                runs = (
                    (
                        await session.execute(
                            select(IngestStageRunRow).where(
                                IngestStageRunRow.document_version_id.in_(version_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                latest_job: dict[str, IngestStageRunRow] = {}
                latest_fail: dict[str, IngestStageRunRow] = {}
                for run in runs:
                    cur = latest_job.get(run.document_version_id)
                    if cur is None or (run.updated_at or _utcnow()) > (cur.updated_at or _utcnow()):
                        latest_job[run.document_version_id] = run
                    if run.status == "failed":
                        cur_fail = latest_fail.get(run.document_version_id)
                        if cur_fail is None or (run.updated_at or _utcnow()) > (
                            cur_fail.updated_at or _utcnow()
                        ):
                            latest_fail[run.document_version_id] = run
                for item in items:
                    vid = item["version_id"]
                    item["job_id"] = latest_job[vid].id if vid in latest_job else None
                    fail = latest_fail.get(vid)
                    item["failed_stage"] = fail.stage if fail else None
                    item["error_code"] = fail.error_code if fail else None
            return items

    async def delete_document_version(self, principal: Principal, version_id: str) -> bool:
        """软删除：版本置 tombstoned 并取消激活；不物理清理向量数据。

        检索侧仅命中 active+ready 版本，tombstone 后即不再被引用。
        """
        async with self.db.session() as session:
            version = await session.get(DocumentVersionRow, version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                return False
            await self.ensure_kb_access(principal, version.kb_id, write=True)
            version.active = False
            version.status = DocumentStatus.TOMBSTONED.value
            remaining = (
                (
                    await session.execute(
                        select(DocumentVersionRow.id).where(
                            DocumentVersionRow.document_id == version.document_id,
                            DocumentVersionRow.active.is_(True),
                            DocumentVersionRow.id != version_id,
                        )
                    )
                )
                .scalars()
                .first()
            )
            if remaining is None:
                doc = await session.get(DocumentRow, version.document_id)
                if doc is not None:
                    doc.status = DocumentStatus.TOMBSTONED.value
                    doc.updated_at = _utcnow()
            await session.commit()
            return True

    async def ensure_kb_access(
        self, principal: Principal, kb_id: str, *, write: bool = False
    ) -> None:
        if not principal.is_admin and kb_id not in principal.kb_ids:
            raise PermissionError("knowledge base access denied")
        async with self.db.session() as session:
            kb = await session.get(KnowledgeBaseRow, kb_id)
            if kb is None or kb.tenant_id != principal.tenant_id or kb.status != "active":
                raise PermissionError("knowledge base access denied")
            if write and not principal.is_admin:
                membership = (
                    await session.execute(
                        select(KnowledgeBaseMembershipRow).where(
                            KnowledgeBaseMembershipRow.principal_id == principal.id,
                            KnowledgeBaseMembershipRow.kb_id == kb_id,
                        )
                    )
                ).scalar_one_or_none()
                if membership is None or membership.role not in {"writer", "admin"}:
                    raise PermissionError("knowledge base write denied")

    async def create_document_with_outbox(
        self,
        *,
        tenant_id: str,
        kb_id: str,
        filename: str,
        blob_key: str,
        source_size_bytes: int = 0,
        options: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        doc_id, version_id, run_id, event_id = (str(uuid4()) for _ in range(4))
        options_json = json.dumps(options or {})
        payload = {
            "job_id": run_id,
            "doc_id": doc_id,
            "document_version_id": version_id,
            "stage": RagStage.PARSE.value,
            "payload_ref": blob_key,
            "attempt": 0,
            "tenant_id": tenant_id,
            "kb_id": kb_id,
            "outbox_event_id": event_id,
            "source_size_bytes": source_size_bytes,
            "options": options or {},
        }
        async with self.db.session() as session:
            session.add(
                DocumentRow(
                    id=doc_id,
                    filename=filename,
                    status=DocumentStatus.UPLOADED.value,
                    blob_key=blob_key,
                )
            )
            session.add(
                DocumentVersionRow(
                    id=version_id,
                    document_id=doc_id,
                    tenant_id=tenant_id,
                    kb_id=kb_id,
                    blob_key=blob_key,
                )
            )
            session.add(
                IngestStageRunRow(
                    id=run_id,
                    document_id=doc_id,
                    document_version_id=version_id,
                    stage=RagStage.PARSE.value,
                    payload_ref=blob_key,
                    source_size_bytes=source_size_bytes,
                    options_json=options_json,
                )
            )
            session.add(
                OutboxEventRow(id=event_id, topic="rag.parse", payload_json=json.dumps(payload))
            )
            await session.commit()
        return {"doc_id": doc_id, "version_id": version_id, "job_id": run_id}

    async def claim_stage(
        self, run_id: str, *, lease_seconds: int | None = None
    ) -> dict[str, Any] | None:
        now = _utcnow()
        async with self.db.session() as session:
            row = await session.get(IngestStageRunRow, run_id, with_for_update=True)
            if row is None or row.status == "succeeded" or row.status == "failed":
                return None
            if row.status == "processing" and row.lease_until and row.lease_until > now:
                return None
            row.status = "processing"
            row.attempt += 1
            row.lease_until = now + timedelta(
                seconds=lease_seconds or settings.rag_stage_lease_seconds
            )
            row.updated_at = now
            await session.commit()
            return {
                "id": row.id,
                "attempt": row.attempt,
                "document_id": row.document_id,
                "document_version_id": row.document_version_id,
                "stage": row.stage,
            }

    async def complete_stage(
        self,
        *,
        run_id: str,
        payload_ref: str,
        content_hash: str | None,
        chunk_count: int | None = None,
        stats: dict[str, Any] | None = None,
        prev_payload_ref: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        now = _utcnow()
        async with self.db.session() as session:
            run = await session.get(IngestStageRunRow, run_id, with_for_update=True)
            if run is None or run.status != "processing":
                raise RuntimeError("stage is not claimed")
            run.status = "succeeded"
            run.payload_ref = payload_ref
            run.content_hash = content_hash
            run.lease_until = None
            if stats is not None:
                run.stats_json = json.dumps(stats, ensure_ascii=False, default=str)
            if prev_payload_ref is not None:
                run.prev_payload_ref = prev_payload_ref[:1024]
            if duration_ms is not None:
                run.duration_ms = int(duration_ms)
            run.updated_at = now
            stage = RagStage(run.stage)
            doc = await session.get(DocumentRow, run.document_id, with_for_update=True)
            version = await session.get(
                DocumentVersionRow, run.document_version_id, with_for_update=True
            )
            assert doc is not None and version is not None
            if stage == RagStage.INDEX:
                # reindex 克隆版本不参与文档级 active 切换，由 cutover 统一切换
                if version.clone_of_version_id is not None:
                    version.status = DocumentStatus.READY.value
                    await session.commit()
                    return
                kb = await session.get(KnowledgeBaseRow, version.kb_id)
                media_document = str(run.options_json or "").find('"media"') >= 0
                if media_document and kb and kb.media_publish_mode == "manual":
                    version.status = "awaiting_review"
                    doc.status = "awaiting_review"
                    if chunk_count is not None:
                        doc.chunk_count = chunk_count
                    await session.commit()
                    return
                old_versions = await session.execute(
                    select(DocumentVersionRow).where(
                        DocumentVersionRow.document_id == run.document_id,
                        DocumentVersionRow.id != version.id,
                        DocumentVersionRow.active.is_(True),
                    )
                )
                for old_version in old_versions.scalars():
                    old_version.active = False
                version.status = DocumentStatus.READY.value
                version.active = True
                doc.status = DocumentStatus.READY.value
                if chunk_count is not None:
                    doc.chunk_count = chunk_count
            else:
                next_stage = {
                    RagStage.PARSE: RagStage.CHUNK,
                    RagStage.CHUNK: RagStage.EMBED,
                    RagStage.EMBED: RagStage.INDEX,
                }[stage]
                next_run_id, event_id = str(uuid4()), str(uuid4())
                session.add(
                    IngestStageRunRow(
                        id=next_run_id,
                        document_id=run.document_id,
                        document_version_id=run.document_version_id,
                        stage=next_stage.value,
                        payload_ref=payload_ref,
                        content_hash=content_hash,
                        source_size_bytes=run.source_size_bytes,
                        options_json=run.options_json,
                    )
                )
                event = {
                    "job_id": next_run_id,
                    "doc_id": run.document_id,
                    "document_version_id": run.document_version_id,
                    "stage": next_stage.value,
                    "payload_ref": payload_ref,
                    "attempt": 0,
                    "tenant_id": version.tenant_id,
                    "kb_id": version.kb_id,
                    "content_hash": content_hash,
                    "outbox_event_id": event_id,
                    "source_size_bytes": run.source_size_bytes,
                    "options": json.loads(run.options_json or "{}"),
                }
                session.add(
                    OutboxEventRow(
                        id=event_id, topic=f"rag.{next_stage.value}", payload_json=json.dumps(event)
                    )
                )
                doc.status = {
                    RagStage.PARSE: DocumentStatus.CHUNKING.value,
                    RagStage.CHUNK: DocumentStatus.EMBEDDING.value,
                    RagStage.EMBED: DocumentStatus.INDEXING.value,
                }[stage]
            if content_hash:
                version.content_hash = content_hash
                doc.content_hash = content_hash
            await session.commit()

    async def publish_media_version(self, principal: Principal, version_id: str) -> None:
        """Writer/admin approval activates a successfully indexed media version."""
        async with self.db.session() as session:
            version = await session.get(DocumentVersionRow, version_id, with_for_update=True)
            if version is None or version.tenant_id != principal.tenant_id:
                raise LookupError("document version not found")
            await self.ensure_kb_access(principal, version.kb_id, write=True)
            if version.status != "awaiting_review":
                raise ValueError("document version is not awaiting review")
            doc = await session.get(DocumentRow, version.document_id, with_for_update=True)
            old_versions = await session.execute(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == version.document_id,
                    DocumentVersionRow.id != version.id,
                    DocumentVersionRow.active.is_(True),
                )
            )
            for old_version in old_versions.scalars():
                old_version.active = False
            version.active, version.status = True, DocumentStatus.READY.value
            if doc:
                doc.status = DocumentStatus.READY.value
            await session.commit()

    async def media_object_for_version(
        self, principal: Principal, version_id: str
    ) -> dict[str, str] | None:
        async with self.db.session() as session:
            version = await session.get(DocumentVersionRow, version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                return None
            if not principal.is_admin and version.kb_id not in principal.kb_ids:
                return None
            document = await session.get(DocumentRow, version.document_id)
            if document is None:
                return None
            return {"object_key": version.blob_key, "filename": document.filename}

    async def save_parent_chunks(
        self, document_version_id: str, chunks: list[dict[str, Any]]
    ) -> None:
        """父块不进入向量索引，仅以 version 范围持久化供 child 命中回填。"""
        async with self.db.session() as session:
            for chunk in chunks:
                if (chunk.get("metadata") or {}).get("kind") != "parent":
                    continue
                parent_id = str(chunk["chunk_id"])
                existing = await session.get(ParentChunkRow, parent_id)
                if existing is None:
                    session.add(
                        ParentChunkRow(
                            id=parent_id,
                            document_version_id=document_version_id,
                            text=str(chunk.get("text") or ""),
                            source=str((chunk.get("metadata") or {}).get("source") or ""),
                        )
                    )
            await session.commit()

    async def hydrate_parent_hits(
        self, hits: list[Any], *, active_version_ids: set[str]
    ) -> list[Any]:
        parent_ids = {str(hit.parent_id) for hit in hits if getattr(hit, "parent_id", None)}
        if not parent_ids:
            return hits
        async with self.db.session() as session:
            rows = await session.execute(
                select(ParentChunkRow).where(ParentChunkRow.id.in_(parent_ids))
            )
            parents = {
                row.id: row
                for row in rows.scalars()
                if row.document_version_id in active_version_ids
            }
        hydrated, seen = [], set()
        for hit in hits:
            parent = parents.get(str(getattr(hit, "parent_id", "")))
            key = parent.id if parent else hit.chunk_id
            if key in seen:
                continue
            seen.add(key)
            if parent:
                hydrated.append(
                    hit.model_copy(update={"text": parent.text, "source": parent.source})
                )
            else:
                hydrated.append(hit)
        return hydrated

    async def fail_stage(
        self, *, run_id: str, error: str, retryable: bool, error_code: str | None = None
    ) -> None:
        async with self.db.session() as session:
            run = await session.get(IngestStageRunRow, run_id, with_for_update=True)
            if run is None:
                return
            terminal = not retryable or run.attempt >= settings.rag_max_retries
            run.status = "failed" if terminal else "queued"
            run.lease_until = None
            run.error_message = error[:4000]
            if error_code is not None:
                run.error_code = error_code[:64]
            run.updated_at = _utcnow()
            if terminal:
                doc = await session.get(DocumentRow, run.document_id, with_for_update=True)
                version = await session.get(
                    DocumentVersionRow, run.document_version_id, with_for_update=True
                )
                if doc:
                    doc.status, doc.error_message = DocumentStatus.FAILED.value, run.error_message
                if version:
                    version.status = DocumentStatus.FAILED.value
            else:
                event_id = str(uuid4())
                version = await session.get(DocumentVersionRow, run.document_version_id)
                if version is None:
                    raise RuntimeError("document version not found")
                payload = {
                    "job_id": run.id,
                    "doc_id": run.document_id,
                    "document_version_id": run.document_version_id,
                    "stage": run.stage,
                    "payload_ref": run.payload_ref,
                    "attempt": run.attempt,
                    "content_hash": run.content_hash,
                    "tenant_id": version.tenant_id,
                    "kb_id": version.kb_id,
                    "outbox_event_id": event_id,
                    "source_size_bytes": run.source_size_bytes,
                    "options": json.loads(run.options_json or "{}"),
                }
                session.add(
                    OutboxEventRow(
                        id=event_id, topic=f"rag.{run.stage}", payload_json=json.dumps(payload)
                    )
                )
            await session.commit()

    async def get_stage_run(self, principal: Principal, run_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(IngestStageRunRow, run_id)
            if row is None:
                return None
            version = await session.get(DocumentVersionRow, row.document_version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                return None
            if not principal.is_admin and version.kb_id not in principal.kb_ids:
                return None
            return {
                "id": row.id,
                "doc_id": row.document_id,
                "document_version_id": row.document_version_id,
                "stage": row.stage,
                "status": row.status,
                "attempt": row.attempt,
                "payload_ref": row.payload_ref,
                "stats": json.loads(row.stats_json or "{}"),
                "prev_payload_ref": row.prev_payload_ref,
                "duration_ms": row.duration_ms,
                "error_code": row.error_code,
                "error_message": row.error_message,
                "updated_at": row.updated_at.isoformat(),
            }

    async def get_version_lineage(
        self, principal: Principal, version_id: str
    ) -> list[dict[str, Any]]:
        """按文档版本返回入库血缘：parse→chunk→embed→index 的阶段产物记录。"""
        async with self.db.session() as session:
            version = await session.get(DocumentVersionRow, version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                return []
            if not principal.is_admin and version.kb_id not in principal.kb_ids:
                return []
            rows = (
                (
                    await session.execute(
                        select(IngestStageRunRow).where(
                            IngestStageRunRow.document_version_id == version_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            stage_order = {stage.value: idx for idx, stage in enumerate(RagStage)}
            ordered = sorted(rows, key=lambda r: stage_order.get(r.stage, 99))
            return [
                {
                    "job_id": row.id,
                    "stage": row.stage,
                    "status": row.status,
                    "attempt": row.attempt,
                    "payload_ref": row.payload_ref,
                    "prev_payload_ref": row.prev_payload_ref,
                    "content_hash": row.content_hash,
                    "stats": json.loads(row.stats_json or "{}"),
                    "duration_ms": row.duration_ms,
                    "error_code": row.error_code,
                    "updated_at": row.updated_at.isoformat(),
                }
                for row in ordered
            ]

    async def replay_failed_stage(self, principal: Principal, run_id: str) -> None:
        if not principal.is_admin:
            raise PermissionError("stage replay requires admin")
        async with self.db.session() as session:
            run = await session.get(IngestStageRunRow, run_id, with_for_update=True)
            if run is None:
                raise LookupError("stage run not found")
            version = await session.get(DocumentVersionRow, run.document_version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                raise PermissionError("stage run access denied")
            if run.status != "failed":
                raise ValueError("only failed stage runs may be replayed")
            event_id = str(uuid4())
            run.status, run.error_message, run.lease_until = "queued", None, None
            session.add(
                OutboxEventRow(
                    id=event_id,
                    topic=f"rag.{run.stage}",
                    payload_json=json.dumps(
                        {
                            "job_id": run.id,
                            "doc_id": run.document_id,
                            "document_version_id": run.document_version_id,
                            "stage": run.stage,
                            "payload_ref": run.payload_ref,
                            "content_hash": run.content_hash,
                            "tenant_id": version.tenant_id,
                            "kb_id": version.kb_id,
                            "outbox_event_id": event_id,
                            "source_size_bytes": run.source_size_bytes,
                            "options": json.loads(run.options_json or "{}"),
                        }
                    ),
                )
            )
            await session.commit()

    async def start_embedding_migration(
        self,
        principal: Principal,
        kb_id: str,
        *,
        target_model: str,
        target_version: str,
    ) -> dict[str, Any]:
        """为 KB 全量活跃文档克隆版本并从 parse 重跑，向量写入隔离集合。

        克隆版本 active=False；切换由 activate_embedding_version 在全部克隆
        就绪后单事务完成，迁移期间在线检索始终读取旧版本集合。
        """
        await self.ensure_kb_access(principal, kb_id, write=True)
        if not principal.is_admin:
            raise PermissionError("embedding migration requires admin")
        if not target_version or target_version == "default":
            raise ValueError("target version must be a non-default identifier")
        async with self.db.session() as session:
            kb = await session.get(KnowledgeBaseRow, kb_id)
            if kb is None:
                raise LookupError("knowledge base not found")
            if kb.embedding_target_version:
                raise ValueError("embedding migration already in flight")
            rows = (
                (
                    await session.execute(
                        select(DocumentVersionRow).where(
                            DocumentVersionRow.kb_id == kb_id,
                            DocumentVersionRow.active.is_(True),
                            DocumentVersionRow.status == DocumentStatus.READY.value,
                            DocumentVersionRow.clone_of_version_id.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            created = 0
            for source in rows:
                clone_id = str(uuid4())
                session.add(
                    DocumentVersionRow(
                        id=clone_id,
                        document_id=source.document_id,
                        tenant_id=source.tenant_id,
                        kb_id=kb_id,
                        blob_key=source.blob_key,
                        content_hash=source.content_hash,
                        status="reindexing",
                        active=False,
                        clone_of_version_id=source.id,
                    )
                )
                run_id, event_id = str(uuid4()), str(uuid4())
                original_options = json.loads(
                    (
                        await session.execute(
                            select(IngestStageRunRow.options_json).where(
                                IngestStageRunRow.document_version_id == source.id,
                                IngestStageRunRow.stage == RagStage.PARSE.value,
                            )
                        )
                    ).scalar_one_or_none()
                    or "{}"
                )
                options = {
                    **original_options,
                    "embedding": {
                        **(original_options.get("embedding") or {}),
                        "model": target_model,
                        "target_version": target_version,
                    },
                }
                payload = {
                    "job_id": run_id,
                    "doc_id": source.document_id,
                    "document_version_id": clone_id,
                    "stage": RagStage.PARSE.value,
                    "payload_ref": source.blob_key,
                    "attempt": 0,
                    "tenant_id": source.tenant_id,
                    "kb_id": kb_id,
                    "outbox_event_id": event_id,
                    "options": options,
                }
                session.add(
                    IngestStageRunRow(
                        id=run_id,
                        document_id=source.document_id,
                        document_version_id=clone_id,
                        stage=RagStage.PARSE.value,
                        payload_ref=source.blob_key,
                        options_json=json.dumps(options),
                    )
                )
                session.add(
                    OutboxEventRow(id=event_id, topic="rag.parse", payload_json=json.dumps(payload))
                )
                created += 1
            if created == 0:
                raise ValueError("no ready documents to migrate")
            kb.embedding_target_version = target_version
            await session.commit()
            return {"kb_id": kb_id, "target_version": target_version, "documents": created}

    async def embedding_migration_status(self, principal: Principal, kb_id: str) -> dict[str, Any]:
        await self.ensure_kb_access(principal, kb_id, write=False)
        async with self.db.session() as session:
            kb = await session.get(KnowledgeBaseRow, kb_id)
            if kb is None:
                raise LookupError("knowledge base not found")
            clones = (
                (
                    await session.execute(
                        select(DocumentVersionRow.status).where(
                            DocumentVersionRow.kb_id == kb_id,
                            DocumentVersionRow.clone_of_version_id.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            return {
                "kb_id": kb_id,
                "active_embedding_version": kb.embedding_version,
                "target_version": kb.embedding_target_version,
                "total": len(clones),
                "ready": sum(1 for status in clones if status == DocumentStatus.READY.value),
                "failed": sum(1 for status in clones if status == DocumentStatus.FAILED.value),
                "pending": sum(1 for status in clones if status not in {
                    DocumentStatus.READY.value,
                    DocumentStatus.FAILED.value,
                }),
            }

    async def activate_embedding_version(self, principal: Principal, kb_id: str) -> dict[str, Any]:
        """全部克隆就绪后单事务切换：激活克隆、停用原版本、翻转 KB 版本。"""
        await self.ensure_kb_access(principal, kb_id, write=True)
        if not principal.is_admin:
            raise PermissionError("embedding cutover requires admin")
        async with self.db.session() as session:
            kb = await session.get(KnowledgeBaseRow, kb_id, with_for_update=True)
            if kb is None:
                raise LookupError("knowledge base not found")
            target = kb.embedding_target_version
            if not target:
                raise ValueError("no embedding migration in flight")
            clones = (
                (
                    await session.execute(
                        select(DocumentVersionRow).where(
                            DocumentVersionRow.kb_id == kb_id,
                            DocumentVersionRow.clone_of_version_id.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            pending = [c for c in clones if c.status != DocumentStatus.READY.value]
            if pending:
                raise ValueError(f"{len(pending)} clone documents not ready yet")
            switched = 0
            for clone in clones:
                originals = await session.execute(
                    select(DocumentVersionRow).where(
                        DocumentVersionRow.document_id == clone.document_id,
                        DocumentVersionRow.id != clone.id,
                        DocumentVersionRow.active.is_(True),
                    )
                )
                for original in originals.scalars():
                    original.active = False
                clone.active = True
                switched += 1
            kb.embedding_version = target
            kb.embedding_target_version = None
            await session.commit()
            return {"kb_id": kb_id, "activated_version": target, "documents": switched}

    async def active_embedding_versions(self, tenant_id: str, kb_ids: set[str]) -> dict[str, str]:
        """检索侧按 KB 解析当前生效的 embedding 版本（选 collection 用）。"""
        if not kb_ids:
            return {}
        async with self.db.session() as session:
            rows = await session.execute(
                select(KnowledgeBaseRow.id, KnowledgeBaseRow.embedding_version).where(
                    KnowledgeBaseRow.tenant_id == tenant_id,
                    KnowledgeBaseRow.id.in_(kb_ids),
                )
            )
            return {kb_id: version or "default" for kb_id, version in rows.all()}

    async def rag_metrics(self) -> dict[str, Any]:
        """RAG 控制面聚合：队列深度、阶段成败、耗时分布与错误分类维度。"""
        async with self.db.session() as session:
            pending = (
                (
                    await session.execute(
                        select(OutboxEventRow).where(OutboxEventRow.status == "pending")
                    )
                )
                .scalars()
                .all()
            )
            runs = (
                (
                    await session.execute(
                        select(IngestStageRunRow)
                        .order_by(IngestStageRunRow.updated_at.desc())
                        .limit(1000)
                    )
                )
                .scalars()
                .all()
            )
            stage_totals: dict[str, int] = {}
            stage_succeeded: dict[str, int] = {}
            stage_failed: dict[str, int] = {}
            stage_duration_sum: dict[str, int] = {}
            stage_duration_count: dict[str, int] = {}
            failed_by_code: dict[str, int] = {}
            terminal_failed = 0
            leased = 0
            for run in runs:
                stage = run.stage
                stage_totals[stage] = stage_totals.get(stage, 0) + 1
                if run.status == "succeeded":
                    stage_succeeded[stage] = stage_succeeded.get(stage, 0) + 1
                    if run.duration_ms:
                        stage_duration_sum[stage] = stage_duration_sum.get(stage, 0) + run.duration_ms
                        stage_duration_count[stage] = stage_duration_count.get(stage, 0) + 1
                elif run.status == "failed":
                    stage_failed[stage] = stage_failed.get(stage, 0) + 1
                    terminal_failed += 1
                    code = run.error_code or RagErrorCode.INFRA_ERROR.value
                    failed_by_code[code] = failed_by_code.get(code, 0) + 1
                elif run.status == "processing":
                    leased += 1
            stage_stats = {
                stage: {
                    "total": stage_totals.get(stage, 0),
                    "succeeded": stage_succeeded.get(stage, 0),
                    "failed": stage_failed.get(stage, 0),
                    "avg_duration_ms": round(
                        stage_duration_sum[stage] / max(stage_duration_count.get(stage, 1), 1), 1
                    )
                    if stage_duration_count.get(stage)
                    else 0,
                }
                for stage in sorted(stage_totals)
            }
            return {
                "outbox_pending": len(pending),
                "stage_processing": leased,
                "stage_failed_terminal": terminal_failed,
                "recent_runs_sampled": len(runs),
                "stages": stage_stats,
                "failures_by_error_code": failed_by_code,
            }

    async def pending_outbox(self, limit: int | None = None) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(OutboxEventRow)
                        .where(
                            OutboxEventRow.status == "pending",
                            OutboxEventRow.available_at <= _utcnow(),
                        )
                        .order_by(OutboxEventRow.created_at)
                        .limit(limit or settings.rag_outbox_batch_size)
                    )
                )
                .scalars()
                .all()
            )
            return [
                {
                    "id": row.id,
                    "topic": row.topic,
                    "payload": json.loads(row.payload_json),
                    "attempt": row.attempt,
                }
                for row in rows
            ]

    async def mark_outbox_published(self, event_id: str) -> None:
        async with self.db.session() as session:
            row = await session.get(OutboxEventRow, event_id, with_for_update=True)
            if row:
                row.status, row.published_at, row.error_message = "published", _utcnow(), None
                await session.commit()

    async def mark_outbox_failed(self, event_id: str, error: str) -> None:
        async with self.db.session() as session:
            row = await session.get(OutboxEventRow, event_id, with_for_update=True)
            if row:
                row.attempt += 1
                row.error_message = error[:4000]
                await session.commit()
