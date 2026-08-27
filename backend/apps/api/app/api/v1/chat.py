"""对话 SSE：流式执行与 HITL 恢复；业务侧落 Langfuse 指针与会话/消息历史。"""

# FastAPI dependencies are intentionally declared in endpoint signatures.
# ruff: noqa: B008

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from rag.observe import record_retrieval_span
from shared.chat_store import ChatSessionStore, derive_title
from shared.config import settings
from shared.eval_case_store import EvalCaseStore
from shared.logging import get_logger
from shared.rag_store import Principal
from shared.schemas import AgentRunOut, AgentStrategy, ChatRequest

from app.core.deps import take_deposited_rag_diagnostics, take_rag_diagnostics
from app.core.run_tracking import track_run
from app.core.security import require_principal

logger = get_logger(__name__)
router = APIRouter()


async def _collect_low_score_badcase(
    container, *, data: dict[str, Any] | None, tenant_id: str, kb_ids: set[str], question: str
) -> None:
    """重排最高分低于阈值时自动归集 badcase 候选（去重窗口内幂等）。"""
    if not data:
        return
    store: EvalCaseStore | None = getattr(container, "eval_cases", None)
    if store is None:
        return
    top_score = float(data.get("top_score") or 0.0)
    if top_score >= settings.rag_badcase_min_top_score:
        return
    kb_id = min(kb_ids) if kb_ids else None
    try:
        await store.add_candidate(
            tenant_id=tenant_id,
            question=question,
            source="low_score",
            kb_id=kb_id,
            top_score=top_score,
            reason=f"top rerank score {top_score:.3f} below threshold",
        )
    except Exception as exc:  # noqa: BLE001 — 归集失败不影响对话
        logger.warning("badcase collect failed: %s", exc)


class HitlResumeRequest(BaseModel):
    session_id: str
    agent_id: str | None = Field(default=None, min_length=1, max_length=128)
    strategy: AgentStrategy = AgentStrategy.PLAN_EXECUTE
    approved: bool = True
    plan_steps: list[str] | None = None
    message: str = Field(default="", description="原始问题，用于无 checkpoint 降级重跑")
    enable_rag: bool | None = None


def _string_list(value: Any) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _dict_value(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


async def _select_agent_release(container: Any, principal: Any, agent_id: str | None):
    if not agent_id:
        return None
    store = getattr(container, "platform_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="Agent 平台暂不可用")
    release = await store.select_release(
        tenant_id=principal.tenant_id,
        agent_id=agent_id,
        principal_id=principal.id,
    )
    if release is None:
        raise HTTPException(
            status_code=409,
            detail="该 Agent 没有可用的 active Release，请先完成门禁并激活 Release",
        )
    return release


def _diagnostics_for_final(event) -> dict[str, Any] | None:
    """取本请求的检索诊断（run_finished 终态时）：需要 SSE 开关或存在 trace_id。"""
    trace_id = str((event.data or {}).get("trace_id") or "")
    if not settings.rag_sse_diagnostics and not trace_id:
        return None
    return take_rag_diagnostics()


def _spawn_assistant_message(
    store: ChatSessionStore | None,
    *,
    session_id: str,
    data: dict[str, Any],
) -> None:
    """final 后异步落库 assistant 回答；失败只记日志，不影响事件转发。"""

    async def _write() -> None:
        try:
            await store.add_message(
                session_id,
                role="assistant",
                content=str(data.get("answer") or ""),
                run_id=data.get("run_id") or None,
                trace_id=data.get("trace_id") or None,
            )
        except Exception as exc:  # noqa: BLE001 — 历史落库失败不阻塞对话
            logger.warning("assistant message persist failed: %s", exc)

    if store is None:
        return
    answer = str(data.get("answer") or "")
    if not session_id or not answer:
        return
    asyncio.create_task(_write())


async def _record_user_message(
    store: ChatSessionStore | None,
    *,
    principal: Any,
    session_id: str,
    message: str,
) -> None:
    """stream 开始即落 user 消息；客户端自带他人 session 时 404 隐藏存在性。"""
    if store is None:
        return
    owned = await store.check_access(
        session_id,
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        is_admin=principal.is_admin,
    )
    if not owned:
        if await store.exists(session_id):
            raise HTTPException(status_code=404, detail="chat session not found")
        await store.ensure_session(
            session_id,
            tenant_id=principal.tenant_id,
            principal_id=principal.id,
            title=derive_title(message),
        )
    try:
        await store.add_message(session_id, role="user", content=message)
    except Exception as exc:  # noqa: BLE001 — 历史落库失败不阻塞对话
        logger.warning("user message persist failed: %s", exc)


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    container = request.app.state.container
    session_id = body.session_id or str(uuid.uuid4())
    release = await _select_agent_release(container, principal, body.agent_id)
    release_snapshot = _dict_value((release or {}).get("snapshot"))
    release_budget = _dict_value(release_snapshot.get("budget"))
    requested = set(
        _string_list(release_snapshot.get("knowledge_base_ids"))
        if release
        else body.knowledge_base_ids or []
    )
    if requested and (not principal.is_admin and not requested.issubset(principal.kb_ids)):
        raise HTTPException(status_code=403, detail="knowledge base access denied")
    effective_enable_rag = body.enable_rag
    if release and not requested:
        effective_enable_rag = False
    # 明确关闭 RAG 时无需查询租户知识库和 active version；这段查询会阻塞
    # 首个 SSE 事件，闲聊请求应直接进入模型调用。
    if not release and not requested and effective_enable_rag is not False:
        requested = {item["id"] for item in await container.rag_store.list_knowledge_bases(principal)}
    active_versions = (
        await container.rag_store.active_version_ids(principal.tenant_id, requested)
        if requested
        else set()
    )
    # 会话历史：开始即落 user 消息（他人会话 404；新会话在此创建）
    await _record_user_message(
        getattr(container, "chat_sessions", None),
        principal=principal,
        session_id=session_id,
        message=body.message,
    )
    diag_key = uuid.uuid4().hex
    run_id = str(uuid.uuid4())
    scope = {
        "tenant_id": principal.tenant_id,
        "kb_ids": sorted(requested),
        "active_version_ids": sorted(active_versions),
        # LangGraph 子任务里 ContextVar 不可跨回；适配器按此 key 存诊断，终态时取走
        "_diag_key": diag_key,
    }

    async def event_generator():
        events = container.agent.run_stream(
            message=body.message,
            strategy=body.strategy,
            enable_rag=effective_enable_rag,
            session_id=session_id,
            skills=[] if release else list(body.skills or []),
            retrieval_scope=scope,
            run_id=run_id,
            forced_unlocked=_string_list(release_snapshot.get("capability_allowlist"))
            if release
            else None,
            runtime_instructions=[str(release_snapshot.get("system_prompt"))]
            if release and release_snapshot.get("system_prompt")
            else None,
            model=str(release_snapshot.get("model") or "") or None,
            max_iterations=int(release_budget.get("max_steps") or 0) or None,
            trace_name=f"agent.{body.agent_id}.run" if body.agent_id else "agent.run",
        )
        async for event in track_run(
            getattr(container, "run_store", None),
            events,
            run_id=run_id,
            session_id=session_id,
            tenant_id=principal.tenant_id,
            strategy=body.strategy.value if hasattr(body.strategy, "value") else str(body.strategy),
            platform_store=getattr(container, "platform_store", None),
            platform_metrics=getattr(container, "platform_metrics", None),
            principal_id=principal.id,
            release_id=str((release or {}).get("id") or "legacy"),
            release_snapshot=release_snapshot or None,
            platform_budget=release_budget,
        ):
            if event.type == "run_finished":
                # 检索诊断：优先取按请求 key 存放的载荷，回退 ContextVar（兼容直调/单测）
                data = take_deposited_rag_diagnostics(diag_key) or _diagnostics_for_final(event)
                if data:
                    trace_id = str((event.data or {}).get("trace_id") or "")
                    if trace_id:
                        record_retrieval_span(trace_id, data)
                    if settings.rag_sse_diagnostics:
                        payload = {"type": "rag.diagnostics", "data": data}
                        yield f"event: rag.diagnostics\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                try:
                    await _collect_low_score_badcase(
                        container,
                        data=data,
                        tenant_id=principal.tenant_id,
                        kb_ids=set(requested),
                        question=str(body.message),
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("badcase collection skipped: %s", exc)
                _spawn_assistant_message(
                    getattr(container, "chat_sessions", None),
                    session_id=session_id,
                    data=event.data or {},
                )
            payload = event.model_dump()
            yield f"event: {event.type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/chat/resume")
async def chat_resume(
    body: HitlResumeRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """HITL（计划审批 / 工具权限）恢复：续跑同一 checkpoint thread，登记为新 run 行。"""
    container = request.app.state.container
    release = await _select_agent_release(container, principal, body.agent_id)
    release_snapshot = _dict_value((release or {}).get("snapshot"))
    release_budget = _dict_value(release_snapshot.get("budget"))
    requested = set(_string_list(release_snapshot.get("knowledge_base_ids")))
    if not release:
        requested = {item["id"] for item in await container.rag_store.list_knowledge_bases(principal)}
    if requested and (not principal.is_admin and not requested.issubset(principal.kb_ids)):
        raise HTTPException(status_code=403, detail="knowledge base access denied")
    scope = {
        "tenant_id": principal.tenant_id,
        "kb_ids": sorted(requested),
        "active_version_ids": sorted(
            await container.rag_store.active_version_ids(principal.tenant_id, requested)
        ),
    }
    resume_value: dict[str, Any] = {
        "approved": body.approved,
        "plan_steps": body.plan_steps,
    }
    run_id = str(uuid.uuid4())

    async def event_generator():
        events = container.agent.run_stream(
            message=body.message or "(resume)",
            strategy=body.strategy,
            enable_rag=False if release and not requested else body.enable_rag,
            session_id=body.session_id,
            resume_value=resume_value,
            retrieval_scope=scope,
            run_id=run_id,
            forced_unlocked=_string_list(release_snapshot.get("capability_allowlist"))
            if release
            else None,
            runtime_instructions=[str(release_snapshot.get("system_prompt"))]
            if release and release_snapshot.get("system_prompt")
            else None,
            model=str(release_snapshot.get("model") or "") or None,
            max_iterations=int(release_budget.get("max_steps") or 0) or None,
            trace_name=f"agent.{body.agent_id}.resume" if body.agent_id else "agent.resume",
        )
        async for event in track_run(
            getattr(container, "run_store", None),
            events,
            run_id=run_id,
            session_id=str(body.session_id or ""),
            tenant_id=principal.tenant_id,
            strategy=body.strategy.value if hasattr(body.strategy, "value") else str(body.strategy),
            platform_store=getattr(container, "platform_store", None),
            platform_metrics=getattr(container, "platform_metrics", None),
            principal_id=principal.id,
            release_id=str((release or {}).get("id") or "legacy"),
            release_snapshot=release_snapshot or None,
            platform_budget=release_budget,
        ):
            if event.type == "run_finished":
                data = _diagnostics_for_final(event)
                if data:
                    trace_id = str((event.data or {}).get("trace_id") or "")
                    if trace_id:
                        record_retrieval_span(trace_id, data)
                    if settings.rag_sse_diagnostics:
                        payload = {"type": "rag.diagnostics", "data": data}
                        yield f"event: rag.diagnostics\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                _spawn_assistant_message(
                    getattr(container, "chat_sessions", None),
                    session_id=str(body.session_id or ""),
                    data=event.data or {},
                )
            payload = event.model_dump()
            yield f"event: {event.type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


class FeedbackRequest(BaseModel):
    question: str = Field(..., min_length=1, description="被反馈的原始问题")
    verdict: str = Field(default="down", description="up | down；down 触发 badcase 归集")
    reason: str = Field(default="", max_length=2000)
    kb_id: str | None = None
    session_id: str | None = None
    trace_id: str | None = None
    run_id: str | None = None


@router.post("/chat/feedback")
async def chat_feedback(
    body: FeedbackRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """用户反馈：负反馈自动归集为评测候选案例（去重窗口内幂等）。"""
    container = request.app.state.container
    store: EvalCaseStore | None = getattr(container, "eval_cases", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval case store unavailable")
    if body.verdict != "down":
        return {"recorded": False, "reason": "positive feedback not collected"}
    created = await store.add_candidate(
        tenant_id=principal.tenant_id,
        question=body.question,
        source="feedback",
        kb_id=body.kb_id,
        reason=body.reason or "user thumbs-down",
        session_id=body.session_id,
        trace_id=body.trace_id,
        run_id=body.run_id,
    )
    return {"recorded": bool(created), "candidate": created}


@router.get("/chat/runs", response_model=list[AgentRunOut])
async def list_chat_runs(
    request: Request,
    session_id: str,
    limit: int = 50,
    principal: Principal = Depends(require_principal),
):
    """按 session 查询 run 指针；完整轨迹请跟 langfuse_url。"""
    store = request.app.state.container.run_store
    items = await store.list_by_session(
        session_id,
        limit=min(max(limit, 1), 200),
        tenant_id=None if principal.is_admin else principal.tenant_id,
    )
    return items


@router.get("/chat/runs/{run_id}", response_model=AgentRunOut)
async def get_chat_run(
    run_id: str,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    store = request.app.state.container.run_store
    item = await store.get(run_id)
    if item is None:
        raise HTTPException(status_code=404, detail="run not found")
    if (
        not principal.is_admin
        and item.get("tenant_id")
        and item["tenant_id"] != principal.tenant_id
    ):
        raise HTTPException(status_code=404, detail="run not found")
    return item


class SessionRenameRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=256)


def _session_store(request: Request) -> ChatSessionStore | None:
    return getattr(request.app.state.container, "chat_sessions", None)


@router.get("/chat/sessions")
async def list_chat_sessions(
    request: Request,
    limit: int = 100,
    principal: Principal = Depends(require_principal),
):
    """当前调用方可见的会话列表（最近更新倒序）。"""
    store = _session_store(request)
    if store is None:
        raise HTTPException(status_code=503, detail="chat session store unavailable")
    items = await store.list_sessions(
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        is_admin=principal.is_admin,
        limit=limit,
    )
    return {"items": items}


@router.get("/chat/sessions/{session_id}/messages")
async def list_session_messages(
    session_id: str,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """按发生顺序返回会话全部消息；他人/不存在会话统一 404。"""
    store = _session_store(request)
    if store is None:
        raise HTTPException(status_code=503, detail="chat session store unavailable")
    items = await store.list_messages(
        session_id,
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        is_admin=principal.is_admin,
    )
    if items is None:
        raise HTTPException(status_code=404, detail="chat session not found")
    return {"items": items}


@router.patch("/chat/sessions/{session_id}")
async def rename_chat_session(
    session_id: str,
    body: SessionRenameRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    store = _session_store(request)
    if store is None:
        raise HTTPException(status_code=503, detail="chat session store unavailable")
    item = await store.rename_session(
        session_id,
        title=body.title,
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        is_admin=principal.is_admin,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="chat session not found")
    return item


@router.delete("/chat/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """删除会话并级联删除消息。"""
    store = _session_store(request)
    if store is None:
        raise HTTPException(status_code=503, detail="chat session store unavailable")
    deleted = await store.delete_session(
        session_id,
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        is_admin=principal.is_admin,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="chat session not found")
    return {"deleted": True}
