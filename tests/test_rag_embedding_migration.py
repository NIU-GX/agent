"""embedding 版本迁移生命周期测试：克隆重跑 → cutover 原子切换。"""

from __future__ import annotations

import pytest
from shared.db import Database, DocumentRow
from shared.rag_store import KnowledgeBaseRow, ProductionRagStore
from shared.schemas import DocumentStatus


def _principal(kb_id: str):
    from shared.rag_store import Principal

    return Principal(id="p1", tenant_id="t1", role="admin", kb_ids={kb_id})


async def _seed_ready_document(store: ProductionRagStore, db: Database, kb_id: str) -> str:
    record = await store.create_document_with_outbox(
        tenant_id="t1",
        kb_id=kb_id,
        filename="a.pdf",
        blob_key="raw/t1/kb/a.pdf",
    )
    # 直接把初始版本置为 ready+active，模拟已完成入库的存量文档
    from shared.rag_store import DocumentVersionRow

    async with db.session() as session:
        version = await session.get(DocumentVersionRow, record["version_id"])
        version.status = DocumentStatus.READY.value
        version.active = True
        document = await session.get(DocumentRow, record["doc_id"])
        if document is None:
            session.add(
                DocumentRow(
                    id=record["doc_id"],
                    filename="a.pdf",
                    status=DocumentStatus.READY.value,
                    blob_key="raw/t1/kb/a.pdf",
                )
            )
        else:
            document.status = DocumentStatus.READY.value
        await session.commit()
    return record["doc_id"]


@pytest.mark.asyncio
async def test_migration_lifecycle_keeps_retrieval_on_single_version():
    pytest.importorskip("aiosqlite")
    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = ProductionRagStore(db)

    kb_id = "kb-mig"
    async with db.session() as session:
        session.add(KnowledgeBaseRow(id=kb_id, tenant_id="t1", name="mig"))
        await session.commit()

    principal = _principal(kb_id)
    doc_id = await _seed_ready_document(store, db, kb_id)

    # 清掉种子文档自带的初始 outbox 事件，只统计迁移产生的链条
    from shared.rag_store import OutboxEventRow
    from sqlalchemy import update

    async with db.session() as session:
        await session.execute(
            update(OutboxEventRow).where(OutboxEventRow.status == "pending").values(status="published")
        )
        await session.commit()

    started = await store.start_embedding_migration(
        principal, kb_id, target_model="bge-m3", target_version="bge-v1"
    )
    assert started == {"kb_id": kb_id, "target_version": "bge-v1", "documents": 1}

    # 迁移进行中重复发起被拒
    with pytest.raises(ValueError):
        await store.start_embedding_migration(
            principal, kb_id, target_model="bge-m3", target_version="v9"
        )

    # 沿 Outbox 链条跑完 parse→chunk→embed→index 四阶段
    processed = 0
    for _ in range(16):
        events = await store.pending_outbox()
        if not events:
            break
        event = events[0]
        payload = event["payload"]
        run_id = payload["job_id"]
        claimed = await store.claim_stage(run_id)
        if claimed is None:
            raise AssertionError("migration stage should be claimable")
        await store.complete_stage(
            run_id=run_id,
            payload_ref=f"{payload['stage']}/clone.json",
            content_hash="hash",
            chunk_count=3 if payload["stage"] == "index" else None,
        )
        await store.mark_outbox_published(event["id"])
        processed += 1
    assert processed == 4

    status = await store.embedding_migration_status(principal, kb_id)
    assert status["total"] == 1 and status["ready"] == 1 and status["pending"] == 0
    assert status["active_embedding_version"] == "default"

    # 未切换前：原版本仍 active（在线检索读旧集合）
    from shared.rag_store import DocumentVersionRow
    from sqlalchemy import select

    async with db.session() as session:
        actives = (
            (
                await session.execute(
                    select(DocumentVersionRow).where(
                        DocumentVersionRow.document_id == doc_id,
                        DocumentVersionRow.active.is_(True),
                        DocumentVersionRow.clone_of_version_id.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(actives) == 1

    result = await store.activate_embedding_version(principal, kb_id)
    assert result == {"kb_id": kb_id, "activated_version": "bge-v1", "documents": 1}

    # 切换后：仅克隆版本 active，KB 版本翻转，迁移标记清空
    async with db.session() as session:
        rows = (
            (
                await session.execute(
                    select(DocumentVersionRow).where(DocumentVersionRow.document_id == doc_id)
                )
            )
            .scalars()
            .all()
        )
        actives = [row for row in rows if row.active]
        assert len(actives) == 1 and actives[0].clone_of_version_id is not None
        kb = await session.get(KnowledgeBaseRow, kb_id)
        assert kb.embedding_version == "bge-v1"
        assert kb.embedding_target_version is None

    await db.aclose()
