"""统一 agent loop：消息驱动自循环图（LangGraph 底座）。

节点分工（一个逻辑 step 拆为三个节点以正确支持 interrupt 重入）：
- step：组装 system+transcript → LLM → 无 tool_calls 即终结 / 解析全部 tool_calls
- act：权限门禁（ask 中断发生在任何执行之前）→ 并行执行工具 → 按 call 顺序回灌
- compact：上下文预算检查与压缩（独立更新，便于事件投影对齐）
- hitl_gate：plan 策略首步计划的人工确认（interrupt）

路由：step→act/hitl_gate/END；act→compact；hitl_gate→compact；compact→step/END。
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt
from shared.config import settings
from shared.logging import get_logger

from agent_core.harness.context import ContextManager, estimate_conversation
from agent_core.harness.events import parse_plan_steps
from agent_core.harness.permissions import PermissionEngine, gate_calls
from agent_core.policies import Policy

logger = get_logger(__name__)

#: 强制收尾文案（达到迭代上限时提示基于已有信息作答）
FORCE_FINISH_TEXT = "已达最大推理步数，请基于已有信息作答或缩小问题范围。"

INVALID_JSON_RESULT = {
    "ok": False,
    "error": "tool arguments is not valid JSON",
    "error_code": "invalid_json_arguments",
    "fixable": True,
    "hint": "将 function.arguments 改为合法 JSON 对象后重试",
}


def _user_facing_llm_error(exc: BaseException) -> str:
    """保留完整异常到日志，SSE 只返回可执行的短提示。"""
    text = str(exc)
    lower = text.lower()
    if "free-models-per-day" in lower:
        return "模型服务今日免费额度已用尽，请充值 OpenRouter、配置新的 API Key，或等待额度重置后重试。"
    if "429" in lower or "ratelimit" in lower or "rate limit" in lower:
        return "模型服务当前触发限流，请稍后重试或更换有额度的模型。"
    if "timeout" in lower or "timed out" in lower:
        return "模型服务响应超时，请稍后重试。"
    return "模型服务暂时不可用，请稍后重试。"


def _overwrite(_left: Any, right: Any) -> Any:
    """全量覆盖 reducer：messages 等核心字段每步由节点写入完整值，避免合并歧义。"""
    return right


def merge_lists(left: list[Any], right: list[Any]) -> list[Any]:
    return (left or []) + (right or [])


async def _stream_response(
    llm: Any,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    model: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """消费结构化 LLM stream，并把纯文本增量送到 LangGraph custom stream。"""
    from langgraph.config import get_stream_writer

    writer = get_stream_writer()
    text_parts: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] = {}
    kwargs: dict[str, Any] = {"tools": tools}
    if model:
        kwargs["model"] = model
    async for event in llm.chat_stream_response(messages, **kwargs):
        content = str(event.get("content") or "")
        if content:
            text_parts.append(content)
            writer({"type": "message_delta", "text": content})
        usage.update(event.get("usage") or {})
        for raw in event.get("tool_calls") or []:
            if hasattr(raw, "model_dump"):
                raw = raw.model_dump()
            index = int(raw.get("index", len(calls)) or 0)
            item = calls.setdefault(
                index,
                {
                    "id": "",
                    "type": "function",
                    "function": {"name": "", "arguments": ""},
                },
            )
            item["id"] = str(raw.get("id") or item["id"])
            fn = raw.get("function") or {}
            item["function"]["name"] += str(fn.get("name") or "")
            item["function"]["arguments"] += str(fn.get("arguments") or "")

    raw_calls = [calls[index] for index in sorted(calls)]
    content = "".join(text_parts)
    return (
        {
            "choices": [{"message": {
                "role": "assistant",
                "content": content or None,
                **({"tool_calls": raw_calls} if raw_calls else {}),
            }}],
            "usage": usage,
        },
        not raw_calls and bool(content),
    )


class HarnessState(TypedDict, total=False):
    # ---- transcript 为唯一事实源 ----
    messages: Annotated[list[dict[str, Any]], _overwrite]
    iterations: Annotated[int, _overwrite]
    thoughts: Annotated[list[str], merge_lists]
    done: Annotated[bool, _overwrite]
    error: Annotated[str | None, _overwrite]
    final_answer: Annotated[str, _overwrite]
    streamed_final: Annotated[bool, _overwrite]
    plan_steps: Annotated[list[str], _overwrite]
    plan_emitted: Annotated[bool, _overwrite]
    citations: Annotated[list[dict[str, Any]], _overwrite]
    usage: Annotated[dict[str, int], _overwrite]
    compactions: Annotated[int, _overwrite]
    last_compaction: Annotated[dict[str, Any] | None, _overwrite]
    pending_calls: Annotated[list[dict[str, Any]] | None, _overwrite]
    awaiting_hitl: Annotated[bool, _overwrite]
    hitl_approved: Annotated[bool, _overwrite]
    #: plan 首步计划已入 transcript：本步不终结，经 compact 回 step 开始执行
    plan_continue: Annotated[bool, _overwrite]
    # ---- 运行环境注入（runtime 写入初值）----
    goal: str
    enable_rag: bool
    enable_web_search: bool
    retrieval_scope: dict[str, Any]
    unlocked_tools: list[str]
    active_skills: list[str]
    skill_instructions: list[str]
    agents: list[str]
    depth: int
    thread_id: str


def build_harness_graph(
    *,
    llm: Any,
    tools: Any,
    policy: Policy,
    context_manager: ContextManager | None = None,
    permissions: PermissionEngine | None = None,
    checkpointer: Any = None,
    max_iterations: int | None = None,
    model: str | None = None,
):
    """构建单循环 harness 图；policy 与组件在构建期注入闭包。"""
    ctx = context_manager or ContextManager(llm)
    perm = permissions or PermissionEngine()
    max_iters = int(max_iterations or settings.agent_max_iterations)

    async def step(state: HarnessState) -> dict[str, Any]:
        iterations = int(state.get("iterations") or 0)
        if iterations >= max_iters:
            return {
                "final_answer": str(state.get("final_answer") or FORCE_FINISH_TEXT),
                "done": True,
                "plan_continue": False,
                "thoughts": [f"达到 max_iterations={max_iters}，强制结束。"],
            }

        unlocked = set(state.get("unlocked_tools") or [])
        depth = int(state.get("depth") or 0)
        system = policy.build_system(
            tools=tools,
            unlocked=unlocked,
            skill_instructions=list(state.get("skill_instructions") or []),
            agents=list(state.get("agents") or []),
        )
        messages = list(state.get("messages") or [])
        tools_schema = tools.openai_tools_schema(unlocked=unlocked, include_meta=(depth == 0))
        prompt_messages = [{"role": "system", "content": system}, *messages]
        streamed_final = False
        try:
            if (
                getattr(llm, "supports_structured_stream", False)
                and callable(getattr(llm, "chat_stream_response", None))
                and not policy.expects_plan_first
            ):
                resp, streamed_final = await _stream_response(
                    llm, prompt_messages, tools=tools_schema or None, model=model
                )
            else:
                kwargs: dict[str, Any] = {"tools": tools_schema or None}
                if model:
                    kwargs["model"] = model
                resp = await llm.chat(prompt_messages, **kwargs)
        except Exception as exc:
            logger.exception("harness llm call failed")
            return {"error": _user_facing_llm_error(exc), "done": True}

        message = resp["choices"][0]["message"]
        content = message.get("content")
        raw_calls = message.get("tool_calls") or []
        assistant: dict[str, Any] = {"role": "assistant", "content": content}
        if raw_calls:
            assistant["tool_calls"] = raw_calls
        new_messages = [*messages, assistant]

        usage_prev = dict(state.get("usage") or {})
        usage_resp = resp.get("usage") or {}
        usage_next = {
            "prompt_tokens": int(usage_prev.get("prompt_tokens") or 0)
            + int(usage_resp.get("prompt_tokens") or 0),
            "completion_tokens": int(usage_prev.get("completion_tokens") or 0)
            + int(usage_resp.get("completion_tokens") or 0),
        }

        if not raw_calls:
            if policy.expects_plan_first and not state.get("plan_emitted"):
                plan_steps = parse_plan_steps(str(content or ""))
                ack = {
                    "role": "user",
                    "content": (
                        "计划已记录。请开始执行：可并行的独立任务用 spawn_subagent 派发，"
                        "其余调用合适工具完成；完成后给出最终中文回答。"
                    ),
                }
                updates: dict[str, Any] = {
                    "messages": [*new_messages, ack],
                    "plan_steps": plan_steps,
                    "plan_emitted": True,
                    "plan_continue": True,
                    "thoughts": [f"计划制定完成，共 {len(plan_steps)} 步。"],
                    "usage": usage_next,
                }
                if settings.agent_enable_hitl:
                    updates["awaiting_hitl"] = True
                return updates
            return {
                "messages": new_messages,
                "final_answer": str(content or ""),
                "done": True,
                "plan_continue": False,
                "streamed_final": streamed_final,
                "thoughts": ["推理完成，无需更多工具。"],
                "usage": usage_next,
            }

        prepared: list[dict[str, Any]] = []
        for call in raw_calls:
            fn = call.get("function") or {}
            raw_args = fn.get("arguments")
            invalid_json = False
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                if not isinstance(args, dict):
                    args, invalid_json = {}, True
            except json.JSONDecodeError:
                args, invalid_json = {"_raw": str(raw_args)[:500]}, True
            prepared.append(
                {
                    "call_id": str(call.get("id") or ""),
                    "name": str(fn.get("name") or ""),
                    "args": args,
                    "invalid_json": invalid_json,
                }
            )
        names = ", ".join(c["name"] for c in prepared)
        thought = str(content or "").strip()[:300] or f"决定调用工具: {names}"
        return {
                "messages": new_messages,
            "pending_calls": prepared,
            "iterations": iterations + 1,
            "plan_continue": False,
            "thoughts": [thought],
            "usage": usage_next,
        }

    async def act(state: HarnessState) -> dict[str, Any]:
        pending = list(state.get("pending_calls") or [])
        _allowed_idx, denied = await gate_calls(perm, pending, interrupt)

        runnable: list[tuple[int, dict[str, Any]]] = []
        results: dict[str, dict[str, Any]] = {}

        def _finish(call: dict[str, Any], result: dict[str, Any]) -> None:
            results[call["call_id"]] = result

        for idx, call in enumerate(pending):
            if idx in denied:
                _finish(call, denied[idx])
            elif call.get("invalid_json"):
                _finish(call, dict(INVALID_JSON_RESULT))
            else:
                runnable.append((idx, call))

        async def _run_one(call: dict[str, Any]) -> dict[str, Any]:
            try:
                return await tools.call(
                    call["name"], call["args"], state=dict(state), call_id=call["call_id"]
                )
            except Exception as exc:
                logger.exception("tool %s raised", call["name"])
                return {"ok": False, "error": str(exc), "error_code": "tool_exception"}

        # 分波执行：串行类工具各自独占一波保持相对顺序；只读类同波并行
        waves: list[list[dict[str, Any]]] = []
        concurrent: list[dict[str, Any]] = []

        def flush() -> None:
            if concurrent:
                waves.append(list(concurrent))
                concurrent.clear()

        for _, call in sorted(runnable, key=lambda item: item[0]):
            if getattr(tools, "is_sequential", lambda _n: False)(call["name"]):
                flush()
                waves.append([call])
            else:
                concurrent.append(call)
        flush()

        for wave in waves:
            outcomes = await asyncio.gather(*(_run_one(c) for c in wave), return_exceptions=True)
            for call, outcome in zip(wave, outcomes, strict=True):
                if isinstance(outcome, BaseException):
                    _finish(call, {"ok": False, "error": str(outcome), "error_code": "tool_exception"})
                else:
                    _finish(call, dict(outcome or {}))

        citations = list(state.get("citations") or [])
        known_ids = {str(c.get("chunk_id")) for c in citations if isinstance(c, dict)}
        usage = dict(state.get("usage") or {})
        tool_msgs: list[dict[str, Any]] = []

        for call in pending:  # 按原 tool_call 顺序回灌
            result = results.get(call["call_id"]) or {"ok": False, "error": "missing result"}
            public = {
                k: v
                for k, v in result.items()
                if not str(k).startswith("_") and k != "state_patch"
            }
            tool_msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": call["call_id"],
                    "name": call["name"],
                    "content": json.dumps(public, ensure_ascii=False, default=str),
                }
            )
            internal_usage = result.get("_usage")
            if isinstance(internal_usage, dict):
                for key in ("prompt_tokens", "completion_tokens"):
                    usage[key] = int(usage.get(key) or 0) + int(internal_usage.get(key) or 0)
            if not result.get("ok"):
                continue
            hits = result.get("citations") or (result.get("hits") if call["name"] == "retrieve" else None)
            for hit in hits or []:
                cid = str(hit.get("chunk_id")) if isinstance(hit, dict) else str(hit)
                if cid not in known_ids:
                    known_ids.add(cid)
                    citations.append(hit)

        updates: dict[str, Any] = {
            "messages": [*(state.get("messages") or []), *tool_msgs],
            "pending_calls": None,
            "usage": usage,
        }
        if len(citations) != len(state.get("citations") or []):
            updates["citations"] = citations
        # activate_skill 的动态解锁 / 指令注入经 state_patch 合入
        patch_source = next(
            (results[c["call_id"]] for c in pending if "state_patch" in (results.get(c["call_id"]) or {})),
            None,
        )
        if patch_source:
            patch = patch_source["state_patch"]
            updates.update({k: v for k, v in patch.items() if k in {
                "active_skills", "unlocked_tools", "skill_instructions",
            }})
            if patch.get("skill_event"):
                updates.setdefault("thoughts", []).append(f"Skill 已激活: {patch['skill_event'].get('name')}")
        return updates

    async def hitl_gate(state: HarnessState) -> dict[str, Any]:
        decision = interrupt(
            {
                "kind": "plan_approval",
                "plan_steps": list(state.get("plan_steps") or []),
                "message": "请确认或修改执行计划后继续",
            }
        )
        steps = list(state.get("plan_steps") or [])
        approved = True
        if isinstance(decision, dict):
            approved = bool(decision.get("approved", True))
            if decision.get("plan_steps"):
                steps = [str(s) for s in decision["plan_steps"]]
        elif decision is False:
            approved = False
        if not approved:
            return {
                "awaiting_hitl": False,
                "done": True,
                "final_answer": "用户拒绝了执行计划，任务已取消。",
                "thoughts": ["计划被人工拒绝。"],
            }
        return {
            "awaiting_hitl": False,
            "hitl_approved": True,
            "plan_steps": steps,
            "thoughts": ["计划已获人工确认。"],
        }

    async def compact(state: HarnessState) -> dict[str, Any]:
        system = policy.build_system(
            tools=tools,
            unlocked=set(state.get("unlocked_tools") or []),
            skill_instructions=list(state.get("skill_instructions") or []),
            agents=list(state.get("agents") or []),
        )
        messages = list(state.get("messages") or [])
        before = estimate_conversation(system, messages)
        if before <= ctx.limit:
            return {}
        fit = await ctx.fit(system, messages)
        if fit.compaction is None or fit.compaction.get("dropped_messages", 0) <= 0:
            return {}
        return {
            "messages": fit.messages,
            "compactions": int(state.get("compactions") or 0) + 1,
            "last_compaction": fit.compaction,
        }

    graph = StateGraph(HarnessState)
    graph.add_node("step", step)
    graph.add_node("act", act)
    graph.add_node("hitl_gate", hitl_gate)
    graph.add_node("compact", compact)
    graph.set_entry_point("step")

    def route_after_step(state: HarnessState) -> str:
        if state.get("pending_calls"):
            return "act"
        if state.get("awaiting_hitl"):
            return "hitl_gate"
        if state.get("plan_continue"):
            # 计划首步已确认入 transcript：继续执行（经 compact 做预算检查）
            return "compact"
        return END

    def route_after_compact(state: HarnessState) -> str:
        if state.get("done") or state.get("error"):
            return END
        return "step"

    graph.add_conditional_edges(
        "step",
        route_after_step,
        {"act": "act", "hitl_gate": "hitl_gate", "compact": "compact", END: END},
    )
    graph.add_edge("act", "compact")
    graph.add_edge("hitl_gate", "compact")
    graph.add_conditional_edges(
        "compact",
        route_after_compact,
        {"step": "step", END: END},
    )
    return graph.compile(checkpointer=checkpointer)
