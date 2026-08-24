"""会话历史测试：chat_store CRUD/隔离/级联删除 + 文档列表失败摘要与软删除。"""

from __future__ import annotations

import pytest

pytest.importorskip("aiosqlite")

from shared.chat_store import ChatSessionStore, derive_title
from shared.db import Database, DocumentRow
from shared.rag_store import (
    IngestStageRunRow,
    KnowledgeBaseRow,
    Principal,
    ProductionRagStore,
)
from shared.schemas import DocumentStatus


@pytest.mark.asyncio
async def test_derive_title_truncates_and_compacts():
    assert derive_title("  如何   申请权限？ ") == "如何 申请权限？"
    long = "这是一个非常长的提问" * 5
    title = derive_title(long)
    assert len(title) <= 26 * 2  # 截断 26 字符（CJK 计 1）加省略号
    assert title.endswith("...")
    assert derive_title("   ") == "新对话"


@pytest.mark.asyncio
async def test_session_lifecycle_isolation_and_cascade():
    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = ChatSessionStore(db)

    # 首问建会话并落 user 消息，标题自动取首问
    await store.ensure_session(
        "s1", tenant_id="t1", principal_id="p1"
    )  # 无标题 → 默认「新对话」
    first = await store.add_message("s1", role="user", content="知识库怎么配置？")
    assert first["role"] == "user"

    async def sessions_for(tenant: str, principal: str):
        return await store.list_sessions(tenant_id=tenant, principal_id=principal, is_admin=False)

    mine = await sessions_for("t1", "p1")
    assert len(mine) == 1 and mine[0]["id"] == "s1"
    assert mine[0]["title"] == "知识库怎么配置？"  # 默认标题被首条 user 消息覆盖

    # final 落 assistant 回答
    await store.add_message(
        "s1",
        role="assistant",
        content="按以下步骤配置…",
        run_id="r1",
        trace_id="tr1",
    )
    msgs = await store.list_messages(
        "s1", tenant_id="t1", principal_id="p1", is_admin=False
    )
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["run_id"] == "r1"

    # 同会话追问：列表仍只有一条，updated_at 刷新排序在前
    s2 = "s2"
    await store.ensure_session(s2, tenant_id="t1", principal_id="p1", title="另一个会话")
    await store.add_message(s2, role="user", content="第二个问题")
    again = await sessions_for("t1", "p1")
    assert [item["id"] for item in again] == ["s2", "s1"]  # 最近更新倒序
    await store.add_message("s1", role="user", content="追问内容")
    refreshed = await sessions_for("t1", "p1")
    assert [item["id"] for item in refreshed] == ["s1", "s2"]

    # 隔离：他人/他租户不可见
    assert (await sessions_for("t1", "p2")) == []
    assert (await sessions_for("t2", "p1")) == []
    assert (
        await store.check_access("s1", tenant_id="t2", principal_id="p1", is_admin=False)
    ) is False
    assert (
        await store.check_access("s1", tenant_id="t1", principal_id="p2", is_admin=False)
    ) is False
    assert (
        await store.list_messages("s1", tenant_id="t1", principal_id="p2", is_admin=False)
        is None
    )

    # 改名 + 级联删除
    renamed = await store.rename_session(
        "s1", title="  自定义 标题  ", tenant_id="t1", principal_id="p1", is_admin=False
    )
    assert renamed is not None and renamed["title"] == "自定义 标题"
    assert (
        await store.delete_session("s1", tenant_id="t1", principal_id="p1", is_admin=True)
    ) is True
    assert (await sessions_for("t1", "p1"))[0]["id"] == "s2"
    assert (
        await store.list_messages("s1", tenant_id="t1", principal_id="p1", is_admin=True)
        is None
    )

    # 非法角色拒绝
    with pytest.raises(ValueError):
        await store.add_message("s2", role="system", content="x")

    await db.aclose()


def _principal(kb_id: str) -> Principal:
    return Principal(id="p1", tenant_id="t1", role="admin", kb_ids={kb_id})


async def _seed_active_document(store: ProductionRagStore, db: Database, kb_id: str) -> str:
    from shared.rag_store import DocumentVersionRow

    record = await store.create_document_with_outbox(
        tenant_id="t1", kb_id=kb_id, filename="a.pdf", blob_key="raw/t1/kb/a.pdf"
    )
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
    return f'{record["doc_id"]}:{record["version_id"]}'


@pytest.mark.asyncio
async def test_document_list_failure_summary_and_tombstone():
    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = ProductionRagStore(db)
    kb_id = "kb-hist"
    async with db.session() as session:
        session.add(KnowledgeBaseRow(id=kb_id, tenant_id="t1", name="hist"))
        await session.commit()
    principal = _principal(kb_id)
    seeded = await _seed_active_document(store, db, kb_id)
    doc_id, version_id = seeded.split(":", 1)

    # 构造一次 index 阶段失败（outbox 已建 parse 行，不可重复插入同阶段）
    async with db.session() as session:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        session.add(
            IngestStageRunRow(
                id="job-index-1",
                document_id=doc_id,
                document_version_id=version_id,
                stage="index",
                status="failed",
                attempt=3,
                payload_ref="index/a.json",
                error_code="embed_upstream_timeout",
                error_message="上游超时",
                updated_at=now + timedelta(seconds=1),
            )
        )
        doc = await session.get(DocumentRow, doc_id)
        doc.error_message = "上游超时"
        await session.commit()

    items = await store.list_documents_for_scope(principal, {kb_id})
    assert len(items) == 1
    item = items[0]
    assert item["error_message"] == "上游超时"
    assert item["failed_stage"] == "index"
    assert item["error_code"] == "embed_upstream_timeout"
    assert item["job_id"] == "job-index-1"

    # kb 过滤：无权限库返回 403 由 API 层负责；此处验证空 scope 直接为空
    assert await store.list_documents_for_scope(principal, set()) == []

    # 软删除：版本 tombstone、文档无活跃版本后同样标记
    assert await store.delete_document_version(principal, version_id) is True
    items_after = await store.list_documents_for_scope(principal, {kb_id})
    assert items_after == []
    async with db.session() as session:
        from shared.rag_store import DocumentVersionRow

        version = await session.get(DocumentVersionRow, version_id)
        assert version.status == DocumentStatus.TOMBSTONED.value
        assert version.active is False
        doc = await session.get(DocumentRow, doc_id)
        assert doc.status == DocumentStatus.TOMBSTONED.value

    # 重复删除同一版本：已不存在活跃约束，但版本仍在 → 幂等返回 True；未知版本 False
    assert await store.delete_document_version(principal, version_id) is True
    assert await store.delete_document_version(principal, "missing") is False

    await db.aclose()
