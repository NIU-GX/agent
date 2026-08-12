"""Plan-and-Execute：依赖 DAG 并行执行 → 汇总 → Critic。"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from langgraph.graph import END, StateGraph
from langgraph.types import Send
from shared.config import settings

from agent_core.nodes import critic_answer
from agent_core.prompts import BuiltinPromptProvider, PromptProvider
from agent_core.state import AgentState
from agent_core.tools.registry import ToolRegistry


def build_plan_execute_graph(
    *,
    llm: Any,
    tools: ToolRegistry,
    checkpointer: Any = None,
    prompts: PromptProvider | None = None,
):
    provider = prompts or BuiltinPromptProvider()

    async def planner(state: AgentState) -> dict[str, Any]:
        body = await llm.chat(
            [
                {"role": "system", "content": provider.get("plan_execute.planner")},
                {"role": "user", "content": state["message"]},
            ]
        )
        content = body["choices"][0]["message"]["content"] or ""
        tasks = _parse_plan(content, state["message"])
        return {
            "plan_steps": [task["task"] for task in tasks],
            "plan_tasks": {task["id"]: task for task in tasks},
            "plan_completed": [],
            "plan_results": {},
            "plan_context_parts": {},
            "plan_citation_parts": {},
            "current_step": 0,
            "thoughts": [f"计划制定完成，共 {len(tasks)} 个任务，按依赖关系调度。"],
            "awaiting_hitl": bool(settings.agent_enable_hitl),
            "done": False,
        }

    async def hitl_gate(state: AgentState) -> dict[str, Any]:
        """人工确认计划；编辑后的文本步骤回退为串行 DAG。"""
        if not settings.agent_enable_hitl:
            return {"awaiting_hitl": False, "hitl_approved": True}
        if state.get("hitl_approved"):
            return {"awaiting_hitl": False}
        from langgraph.types import interrupt

        decision = interrupt(
            {
                "kind": "plan_approval",
                "plan_steps": state.get("plan_steps") or [],
                "message": "请确认或修改执行计划后继续",
            }
        )
        approved = True
        steps = state.get("plan_steps") or []
        if isinstance(decision, dict):
            approved = bool(decision.get("approved", True))
            if decision.get("plan_steps"):
                steps = [str(step) for step in decision["plan_steps"]]
        elif decision is False:
            approved = False
        if not approved:
            return {
                "final_answer": "用户拒绝了执行计划，任务已取消。",
                "done": True,
                "awaiting_hitl": False,
                "hitl_approved": False,
            }
        if steps != state.get("plan_steps"):
            tasks = _sequential_tasks(steps, state["message"])
            return {
                "plan_steps": [task["task"] for task in tasks],
                "plan_tasks": {task["id"]: task for task in tasks},
                "awaiting_hitl": False,
                "hitl_approved": True,
                "thoughts": ["计划已编辑并获人工确认，将按顺序执行。"],
            }
        return {
            "awaiting_hitl": False,
            "hitl_approved": True,
            "thoughts": ["计划已获人工确认。"],
        }

    def scheduler(state: AgentState) -> dict[str, Any]:
        completed = set(state.get("plan_completed") or [])
        return {
            "current_step": len(completed),
            "thoughts": [f"已完成 {len(completed)}/{len(state.get('plan_tasks') or {})} 个计划任务。"],
        }

    def dispatch_ready_tasks(state: AgentState) -> list[Send] | str:
        tasks = state.get("plan_tasks") or {}
        completed = set(state.get("plan_completed") or [])
        if len(completed) >= len(tasks):
            return "synthesizer"

        ready = [
            task_id
            for task_id, task in tasks.items()
            if task_id not in completed
            and set(task.get("depends_on") or []).issubset(completed)
        ]
        if not ready:
            # _parse_plan 会拒绝循环依赖；此分支仅防御 checkpoint 被外部篡改。
            return "synthesizer"
        return [
            Send("executor", {**state, "current_plan_task": task_id})
            for task_id in ready
        ]

    async def executor(state: AgentState) -> dict[str, Any]:
        task_id = str(state.get("current_plan_task") or "")
        task_spec = (state.get("plan_tasks") or {}).get(task_id) or {}
        step = str(task_spec.get("task") or state["message"])
        unlocked = set(state.get("unlocked_tools") or [])
        call_state = dict(state)

        calls: list[tuple[str, dict[str, Any], Any]] = []
        if state.get("enable_rag"):
            calls.append(("retrieve", {"query": step}, tools.call("retrieve", {"query": step}, state=call_state)))

        calc_expr = _extract_expr(step)
        if calc_expr:
            calls.append(
                (
                    "calculator",
                    {"expression": calc_expr},
                    tools.call("calculator", {"expression": calc_expr}, state=call_state),
                )
            )

        if "http_get" in unlocked and "http" in step.lower():
            urls = re.findall(r"https://[^\s]+", step)
            if urls:
                calls.append(("http_get", {"url": urls[0]}, tools.call("http_get", {"url": urls[0]}, state=call_state)))

        raw_results = await asyncio.gather(*(call[2] for call in calls)) if calls else []
        tool_results = {name: result for (name, _, _), result in zip(calls, raw_results, strict=True)}
        history = [
            {"name": name, "arguments": arguments, "result": result, "plan_task": task_id}
            for (name, arguments, _), result in zip(calls, raw_results, strict=True)
        ]

        retrieve_result = tool_results.get("retrieve") or {}
        own_context = ""
        own_citations: list[Any] = []
        if retrieve_result.get("ok") and not retrieve_result.get("skipped"):
            own_context = str(retrieve_result.get("context") or "")
            own_citations = list(retrieve_result.get("hits") or [])

        prior_results = state.get("plan_results") or {}
        dependencies = task_spec.get("depends_on") or []
        dependency_context = "\n\n".join(
            f"[{dep}] {prior_results.get(dep, {}).get('answer', '')}"
            for dep in dependencies
            if prior_results.get(dep)
        )
        user_content = (
            f"总问题: {state['message']}\n当前任务: {step}\n"
            f"前置任务结果:\n{dependency_context or '无'}\n\n检索上下文:\n{own_context}"
        )
        calc_result = tool_results.get("calculator") or {}
        if calc_result.get("ok"):
            user_content += f"\n计算结果: {calc_result.get('result')}"
        http_result = tool_results.get("http_get") or {}
        if http_result.get("ok"):
            user_content += f"\nHTTP 结果: {str(http_result)[:2000]}"

        skill_body = "\n\n".join(state.get("skill_instructions") or [])
        system = provider.get("plan_execute.executor")
        if skill_body:
            system += f"\n\n已激活 Skill:\n{skill_body}"
        body = await llm.chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ]
        )
        partial = body["choices"][0]["message"]["content"] or ""
        return {
            "plan_completed": [task_id],
            "plan_results": {task_id: {"task": step, "answer": partial}},
            "plan_context_parts": {task_id: own_context},
            "plan_citation_parts": {task_id: own_citations},
            "thoughts": [f"完成计划任务 {task_id}: {step}"],
            "tool_history": history,
        }

    async def synthesizer(state: AgentState) -> dict[str, Any]:
        tasks = state.get("plan_tasks") or {}
        results = state.get("plan_results") or {}
        context_parts = state.get("plan_context_parts") or {}
        citation_parts = state.get("plan_citation_parts") or {}
        intermediate = "\n\n".join(
            f"### {task_id}: {task.get('task', '')}\n{results.get(task_id, {}).get('answer', '')}"
            for task_id, task in tasks.items()
        )
        context = "\n\n".join(
            f"[{task_id}]\n{context_parts.get(task_id, '')}"
            for task_id in tasks
            if context_parts.get(task_id)
        )
        citations = [citation for task_id in tasks for citation in citation_parts.get(task_id, [])]
        tokens: list[str] = []
        buf = ""
        async for piece in llm.chat_stream(
            [
                {"role": "system", "content": provider.get("plan_execute.synthesizer")},
                {"role": "user", "content": f"问题: {state['message']}\n中间结果:\n{intermediate}"},
            ]
        ):
            tokens.append(piece)
            buf += piece
        return {
            "final_answer": buf,
            "context": context,
            "citations": citations,
            "stream_tokens": tokens,
            "thoughts": [f"已汇总 {len(results)} 个计划任务的结果。"],
            "done": False,
        }

    async def critic(state: AgentState) -> dict[str, Any]:
        result = await critic_answer(
            llm,
            question=state["message"],
            answer=state.get("final_answer") or "",
            context=state.get("context") or "",
            require_citation=bool(state.get("enable_rag") and state.get("context")),
            prompts=provider,
        )
        return {
            "final_answer": result["revised"],
            "done": True,
            "thoughts": [f"Critic: {result.get('reason', 'ok')}"],
        }

    graph = StateGraph(AgentState)
    graph.add_node("planner", planner)
    graph.add_node("hitl_gate", hitl_gate)
    graph.add_node("scheduler", scheduler)
    graph.add_node("executor", executor)
    graph.add_node("synthesizer", synthesizer)
    graph.add_node("critic", critic)
    graph.set_entry_point("planner")
    graph.add_edge("planner", "hitl_gate")

    def route_after_hitl(state: AgentState) -> str:
        return "end" if state.get("done") else "scheduler"

    graph.add_conditional_edges(
        "hitl_gate",
        route_after_hitl,
        {"scheduler": "scheduler", "end": END},
    )
    graph.add_conditional_edges("scheduler", dispatch_ready_tasks)
    graph.add_edge("executor", "scheduler")
    graph.add_edge("synthesizer", "critic")
    graph.add_edge("critic", END)
    return graph.compile(checkpointer=checkpointer)


def _parse_plan(content: str, fallback: str) -> list[dict[str, Any]]:
    """读取 planner 的 DAG JSON；旧提示词的逐行输出安全退化成链式任务。"""
    start = content.find("{")
    end = content.rfind("}")
    if start >= 0 and end > start:
        try:
            raw = json.loads(content[start : end + 1]).get("tasks")
        except (json.JSONDecodeError, AttributeError):
            raw = None
        if isinstance(raw, list):
            tasks = _normalize_tasks(raw)
            if tasks and _is_acyclic(tasks):
                return tasks
    steps = [line.strip(" .-)\t") for line in content.splitlines() if line.strip()]
    return _sequential_tasks(steps, fallback)


def _normalize_tasks(raw: list[Any]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for idx, item in enumerate(raw[:5], start=1):
        if not isinstance(item, dict) or not str(item.get("task") or "").strip():
            continue
        candidate = re.sub(r"[^A-Za-z0-9_-]", "_", str(item.get("id") or f"t{idx}"))
        task_id = candidate or f"t{idx}"
        if task_id in used_ids:
            task_id = f"t{idx}"
        used_ids.add(task_id)
        deps = item.get("depends_on") or []
        tasks.append(
            {
                "id": task_id,
                "task": str(item["task"]).strip(),
                "depends_on": [str(dep) for dep in deps] if isinstance(deps, list) else [],
            }
        )
    known_ids = {task["id"] for task in tasks}
    for task in tasks:
        task["depends_on"] = [
            dep for dep in task["depends_on"] if dep in known_ids and dep != task["id"]
        ]
    return tasks


def _is_acyclic(tasks: list[dict[str, Any]]) -> bool:
    pending = {task["id"]: set(task.get("depends_on") or []) for task in tasks}
    while pending:
        ready = [task_id for task_id, deps in pending.items() if not deps]
        if not ready:
            return False
        for task_id in ready:
            pending.pop(task_id)
        for deps in pending.values():
            deps.difference_update(ready)
    return True


def _sequential_tasks(steps: list[str], fallback: str) -> list[dict[str, Any]]:
    clean = [step.strip() for step in steps if step.strip()][:5] or [fallback]
    return [
        {"id": f"t{idx}", "task": step, "depends_on": [f"t{idx - 1}"] if idx > 1 else []}
        for idx, step in enumerate(clean, start=1)
    ]


def _extract_expr(text: str) -> str | None:
    m = re.search(r"[\d\.\s\+\-\*/\(\)]+", text)
    if not m:
        return None
    expr = m.group(0).strip()
    return expr if any(char.isdigit() for char in expr) and any(op in expr for op in "+-*/") else None
