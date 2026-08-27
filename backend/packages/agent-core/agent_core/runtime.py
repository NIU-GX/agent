"""AgentRuntime：统一 harness loop + policy 注入 + Postgres checkpoint + v2 SSE 投影。

四张策略图收敛为一张自循环 harness 图；CoT / ReAct / Plan-Execute 降级为
prompt policy 注入，Multi-Agent 映射为 plan policy + spawn_subagent 派工。
运行级事件（run_started / run_finished / run_failed / hitl_required）在此产出，
过程事件全部经 harness.events.EventProjector 从 transcript 增量投影。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from shared.config import settings
from shared.logging import get_logger
from shared.schemas import AgentStrategy, ChatEvent

from agent_core.harness.context import ContextManager
from agent_core.harness.events import EventProjector
from agent_core.harness.graph import HarnessState, build_harness_graph
from agent_core.harness.permissions import PermissionEngine
from agent_core.harness.subagent import register_spawn_subagent
from agent_core.nodes import llm_route_strategy
from agent_core.nodes.intent import RoutingPlan, classify_routing, heuristic_routing
from agent_core.policies import PlanPolicy, Policy, policy_for
from agent_core.prompts import BuiltinPromptProvider, PromptProvider
from agent_core.skills.registry import SkillRegistry
from agent_core.tools.registry import ToolRegistry
from agent_core.tracing import refresh_trace_ids, start_trace

logger = get_logger(__name__)


def _is_interrupt_exc(exc: BaseException) -> bool:
    if "Interrupt" in type(exc).__name__:
        return True
    return "interrupt" in str(exc).lower()


class AgentRuntime:
    def __init__(
        self,
        *,
        llm: Any,
        tools: ToolRegistry,
        skills: SkillRegistry | None = None,
        prompt_provider: PromptProvider | None = None,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.skills = skills or getattr(tools, "skills", None)
        # 默认内置 Provider：无提示词管理模块时 Agent 仍可独立运行
        self.prompts: PromptProvider = prompt_provider or BuiltinPromptProvider()
        self._checkpointer: Any = None
        self._pg_pool: Any = None
        # 子代理元工具：注册为 meta tier，默认对模型可见
        register_spawn_subagent(tools, self)

    async def setup_checkpointer(self) -> None:
        """挂载 Postgres checkpointer；失败时降级为无持久化图。"""
        if not settings.agent_enable_checkpoint:
            self._checkpointer = None
            return
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
            from psycopg_pool import AsyncConnectionPool

            self._pg_pool = AsyncConnectionPool(
                conninfo=settings.postgres_dsn_sync,
                min_size=1,
                max_size=5,
                open=False,
            )
            await self._pg_pool.open()
            saver = AsyncPostgresSaver(self._pg_pool)
            await saver.setup()
            self._checkpointer = saver
            logger.info("langgraph postgres checkpointer ready")
        except Exception as exc:  # noqa: BLE001
            logger.warning("checkpointer unavailable, running without persistence: %s", exc)
            self._checkpointer = None
            if self._pg_pool is not None:
                await self._pg_pool.close()
                self._pg_pool = None

    async def aclose(self) -> None:
        await self.tools.aclose()
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
        self._checkpointer = None

    # ---------------- 路由 ----------------

    def _available_skill_names(self) -> list[str]:
        if not self.skills:
            return []
        return [item["name"] for item in self.skills.catalog()]

    async def resolve_routing(
        self,
        *,
        message: str,
        strategy: AgentStrategy,
        enable_rag: bool | None,
        skills: list[str] | None,
    ) -> tuple[AgentStrategy, RoutingPlan, bool]:
        """能力路由：决定 strategy / rag / web / skills / agents。

        返回 (chosen_strategy, plan, effective_enable_rag)。
        enable_rag 显式传入时覆盖路由结果；strategy!=AUTO 时保留用户策略。
        """
        available = self._available_skill_names()
        if settings.agent_enable_llm_routing:
            plan = await classify_routing(
                self.llm,
                message,
                available_skills=available,
                prompts=self.prompts,
            )
        else:
            # AUTO 默认走本地路由：路由本身不应再占用一次完整 LLM 首字等待。
            plan = heuristic_routing(message, available_skills=available)

        if strategy != AgentStrategy.AUTO:
            chosen = strategy
            plan.strategy = strategy.value
        else:
            try:
                chosen = AgentStrategy(plan.strategy)
            except ValueError:
                chosen = await llm_route_strategy(self.llm, message, prompts=self.prompts)
                plan.strategy = chosen.value

        if enable_rag is None:
            effective_rag = bool(plan.enable_rag)
        else:
            effective_rag = bool(enable_rag)
            plan.enable_rag = effective_rag

        # 合并客户端预选 skills 与路由建议
        client_skills = list(skills or [])
        merged: list[str] = []
        for name in [*plan.skills, *client_skills]:
            if name and name not in merged:
                merged.append(name)
        if plan.enable_web_search and "web-research" not in merged:
            merged.append("web-research")
        if available:
            merged = [s for s in merged if s in set(available)]
        plan.skills = merged

        if chosen == AgentStrategy.MULTI_AGENT and not plan.agents:
            agents: list[str] = []
            if plan.enable_rag:
                agents.append("rag")
            if plan.enable_web_search:
                agents.append("web")
            agents.append("synth")
            plan.agents = agents

        return chosen, plan, effective_rag

    async def resolve_strategy(self, strategy: AgentStrategy, message: str) -> AgentStrategy:
        if strategy != AgentStrategy.AUTO:
            return strategy
        return await llm_route_strategy(self.llm, message, prompts=self.prompts)

    @staticmethod
    def _policy_for(chosen: AgentStrategy, prompts: PromptProvider, agents: list[str]) -> Policy:
        """策略图 → policy 映射；multi_agent 迁移为 plan + 子代理派工。"""
        if chosen == AgentStrategy.COT:
            return policy_for("cot", prompts)
        if chosen == AgentStrategy.PLAN_EXECUTE:
            return policy_for("plan", prompts)
        if chosen == AgentStrategy.MULTI_AGENT:
            return PlanPolicy(prompts, delegation=True)
        return policy_for("react", prompts)

    def _preactivate_skills(self, skill_names: list[str]) -> dict[str, Any]:
        """会话级预激活 Skills → active_skills / unlocked_tools / skill_instructions。"""
        active: list[str] = []
        unlocked: set[str] = set()
        instructions: list[str] = []
        activated: list[str] = []
        if not self.skills or not skill_names:
            return {
                "active_skills": active,
                "unlocked_tools": sorted(unlocked),
                "skill_instructions": instructions,
                "activated_skills": activated,
            }
        for name in skill_names:
            result = self.skills.activate(name)
            if not result.get("ok"):
                continue
            active.append(name)
            activated.append(name)
            unlocked.update(result.get("unlocked_tools") or [])
            body = result.get("body") or ""
            instructions.append(f"## Skill: {name}\n{body}".strip())
        return {
            "active_skills": active,
            "unlocked_tools": sorted(unlocked),
            "skill_instructions": instructions,
            "activated_skills": activated,
        }

    # ---------------- 主入口 ----------------

    async def run_stream(
        self,
        *,
        message: str,
        strategy: AgentStrategy = AgentStrategy.AUTO,
        enable_rag: bool | None = None,
        session_id: str | None = None,
        resume_value: Any | None = None,
        skills: list[str] | None = None,
        retrieval_scope: dict[str, Any] | None = None,
        depth: int = 0,
        fixed_policy: str | None = None,
        forced_unlocked: list[str] | None = None,
        trace_name: str = "agent.run",
        parent_thread_id: str | None = None,
        run_id: str | None = None,
        model: str | None = None,
        runtime_instructions: list[str] | None = None,
        max_iterations: int | None = None,
    ) -> AsyncIterator[ChatEvent]:
        """执行一次 run 并产出 v2 事件流。

        内部参数（depth/fixed_policy/forced_unlocked/trace_name/parent_thread_id）
        供 spawn_subagent 派生嵌套运行时使用；run_id 可由调用方预生成以登记运行。
        """
        if fixed_policy:
            # fixed_policy 取 policy 名（cot / react / plan），跳过路由
            _policy_to_strategy = {
                "cot": AgentStrategy.COT,
                "react": AgentStrategy.REACT,
                "plan": AgentStrategy.PLAN_EXECUTE,
            }
            chosen = _policy_to_strategy.get(fixed_policy, AgentStrategy.REACT)
            effective_rag = True if enable_rag is None else bool(enable_rag)
            plan = RoutingPlan(
                enable_rag=effective_rag,
                enable_web_search=False,
                strategy=chosen.value,
                reason="fixed policy",
            )
        else:
            chosen, plan, effective_rag = await self.resolve_routing(
                message=message,
                strategy=strategy,
                enable_rag=enable_rag,
                skills=skills,
            )

        thread_id = session_id or str(uuid.uuid4())
        run_id = run_id or str(uuid.uuid4())
        skill_names = list(plan.skills)
        unlock_extra: set[str] = set()
        if plan.enable_web_search:
            unlock_extra.add("web_search")

        trace = start_trace(
            session_id=parent_thread_id or thread_id,
            strategy=chosen.value,
            skills=skill_names,
            enable_rag=effective_rag,
            name=trace_name,
        )

        pre = self._preactivate_skills(skill_names)
        pre["skill_instructions"] = [
            *list(runtime_instructions or []),
            *list(pre.get("skill_instructions") or []),
        ]
        unlocked = set(pre.get("unlocked_tools") or [])
        unlocked.update(unlock_extra)
        if forced_unlocked is not None:
            # 调用方提供的是本次运行最终允许的 optional tools，而不是增量候选集。
            unlocked = set(forced_unlocked)
        pre["unlocked_tools"] = sorted(unlocked)

        yield ChatEvent(
            type="run_started",
            data={
                "run_id": run_id,
                "session_id": thread_id,
                "thread_id": thread_id,
                "strategy": chosen.value,
                "routing": plan.to_dict(),
                "activated_skills": list(pre.get("activated_skills") or []),
                "depth": depth,
                "trace_id": trace.trace_id,
                "langfuse_url": trace.langfuse_url,
            },
        )

        policy = self._policy_for(chosen, self.prompts, list(plan.agents))
        graph = build_harness_graph(
            llm=self.llm,
            tools=self.tools,
            policy=policy,
            context_manager=ContextManager(self.llm, prompts=self.prompts),
            permissions=PermissionEngine(),
            checkpointer=self._checkpointer,
            max_iterations=max_iterations,
            model=model,
        )

        initial: HarnessState = {
            "messages": [{"role": "user", "content": policy.wrap_first_user(message)}],
            "goal": message,
            "iterations": 0,
            "done": False,
            "error": None,
            "final_answer": "",
            "plan_steps": [],
            "plan_emitted": False,
            "citations": [],
            "usage": {},
            "compactions": 0,
            "last_compaction": None,
            "pending_calls": None,
            "awaiting_hitl": False,
            "hitl_approved": False,
            "plan_continue": False,
            "thoughts": [],
            "enable_rag": effective_rag,
            "enable_web_search": bool(plan.enable_web_search),
            "retrieval_scope": dict(retrieval_scope or {}),
            "unlocked_tools": list(pre.get("unlocked_tools") or []),
            "active_skills": list(pre.get("active_skills") or []),
            "skill_instructions": list(pre.get("skill_instructions") or []),
            "agents": list(plan.agents),
            "depth": depth,
            "thread_id": thread_id,
        }

        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        cbs = trace.callbacks()
        if cbs:
            config["callbacks"] = cbs
            config["metadata"] = {
                "langfuse_session_id": parent_thread_id or thread_id,
                "strategy": chosen.value,
                "skills": skill_names,
                "enable_rag": effective_rag,
                "enable_web_search": plan.enable_web_search,
                "depth": depth,
            }
            config["run_name"] = trace_name

        projector = EventProjector()
        all_thoughts: list[str] = []
        final_answer = ""
        final_citations: list[Any] = []
        final_plan: list[str] = []
        iterations = 0
        usage: dict[str, int] = {}
        compactions = 0
        streamed_final = False
        run_error: str | None = None
        # plan 事件只在 step 首次产出计划时发送一次（plan_emitted 标志由 step 节点写入；
        # hitl_gate 恢复段的 plan_steps 更新不重发）
        plan_event_sent = False
        # 多轮会话 / HITL 恢复时，首个含 messages 的更新携带历史 transcript：
        # 以本轮锚点消息（首条 user）为界跳过历史，避免事件重发
        anchor_content = initial["messages"][0]["content"]
        anchored = False

        def _absorb(delta: dict[str, Any]) -> None:
            nonlocal final_answer, final_citations, final_plan, iterations
            nonlocal usage, compactions, run_error, streamed_final
            if delta.get("final_answer"):
                final_answer = str(delta["final_answer"])
            if delta.get("error"):
                run_error = str(delta["error"])
            if delta.get("iterations") is not None:
                iterations = int(delta["iterations"])
            if delta.get("usage"):
                usage = dict(delta["usage"])
            if delta.get("compactions") is not None:
                compactions = int(delta["compactions"])
            if delta.get("plan_steps"):
                final_plan = [str(s) for s in delta["plan_steps"]]
            if delta.get("citations"):
                final_citations = list(delta["citations"])
            if "streamed_final" in delta:
                streamed_final = bool(delta["streamed_final"])

        try:
            from langgraph.types import Command

            if resume_value is not None:
                stream_input: Any = Command(resume=resume_value)
            else:
                stream_input = initial

            stream_mode: Any = "updates"
            if getattr(self.llm, "supports_structured_stream", False):
                stream_mode = ["updates", "custom"]
            async for update in graph.astream(stream_input, config=config, stream_mode=stream_mode):
                if isinstance(update, tuple) and len(update) == 2:
                    mode, payload = update
                    if mode == "custom" and isinstance(payload, dict):
                        if payload.get("type") == "message_delta":
                            yield ChatEvent(type="message_delta", data={"text": str(payload.get("text") or "")})
                        continue
                    update = payload
                if isinstance(update, dict) and "__interrupt__" in update:
                    payload = _serialize_interrupt(update["__interrupt__"])
                    trace = refresh_trace_ids(trace)
                    trace.flush()
                    kind = ""
                    if isinstance(payload, dict):
                        kind = str(payload.get("kind") or "")
                    yield ChatEvent(
                        type="hitl_required",
                        data={
                            "kind": kind or "hitl",
                            "payload": payload,
                            "session_id": thread_id,
                            "run_id": run_id,
                            "trace_id": trace.trace_id,
                            "langfuse_url": trace.langfuse_url,
                        },
                    )
                    return

                if not isinstance(update, dict):
                    continue
                for delta in update.values():
                    if not isinstance(delta, dict):
                        continue
                    # 顺序约定：压缩事件先于该步其余过程事件
                    comp_info = delta.get("last_compaction")
                    if comp_info:
                        for ev in projector.project_compaction(
                            before=int(comp_info.get("before") or 0),
                            after=int(comp_info.get("after") or 0),
                            dropped_messages=int(comp_info.get("dropped_messages") or 0),
                        ):
                            yield ev
                    if delta.get("thoughts") or []:
                        all_thoughts.extend(str(t) for t in delta["thoughts"])
                        for ev in projector.project_thoughts(all_thoughts):
                            yield ev
                    _absorb(delta)
                    if isinstance(delta.get("messages"), list):
                        messages = delta["messages"]
                        if not anchored:
                            anchored = True
                            for idx in range(len(messages) - 1, -1, -1):
                                msg = messages[idx]
                                if (
                                    msg.get("role") == "user"
                                    and msg.get("content") == anchor_content
                                ):
                                    projector.skip_to(idx)
                                    break
                        for ev in projector.project(messages):
                            yield ev
                    # 计划事件在消息投影之后发出：project_plan 会清空文本缓冲，
                    # 避免计划首步文本随后又被当作中间步 thought 重放
                    if delta.get("plan_emitted") and not plan_event_sent:
                        plan_event_sent = True
                        steps = [str(s) for s in (delta.get("plan_steps") or [])]
                        for ev in projector.project_plan(steps):
                            yield ev
                    if delta.get("citations"):
                        for ev in projector.project_citations(list(delta["citations"])):
                            yield ev
        except Exception as exc:
            if _is_interrupt_exc(exc):
                trace = refresh_trace_ids(trace)
                trace.flush()
                yield ChatEvent(
                    type="hitl_required",
                    data={
                        "kind": "hitl",
                        "payload": str(exc),
                        "session_id": thread_id,
                        "run_id": run_id,
                        "trace_id": trace.trace_id,
                        "langfuse_url": trace.langfuse_url,
                    },
                )
                return
            logger.exception("agent run failed")
            trace = refresh_trace_ids(trace)
            trace.flush()
            yield ChatEvent(
                type="run_failed",
                data={
                    "message": str(exc),
                    "run_id": run_id,
                    "session_id": thread_id,
                    "trace_id": trace.trace_id,
                },
            )
            return

        if run_error:
            trace = refresh_trace_ids(trace)
            trace.flush()
            yield ChatEvent(
                type="run_failed",
                data={
                    "message": run_error,
                    "run_id": run_id,
                    "session_id": thread_id,
                    "trace_id": trace.trace_id,
                },
            )
            return

        # 流式路径已经实时发送 message_delta；兼容非流式 FakeLLM 时再做分句投影。
        answer = final_answer
        if not streamed_final:
            for ev in projector.finalize(answer):
                yield ev

        trace = refresh_trace_ids(trace)
        trace.flush()
        yield ChatEvent(
            type="run_finished",
            data={
                "status": "succeeded",
                "answer": answer,
                "citations": final_citations,
                "plan_steps": final_plan,
                "usage": {
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                    "steps": int(iterations),
                    "compactions": int(compactions),
                },
                "session_id": thread_id,
                "run_id": run_id,
                "strategy": chosen.value,
                "routing": plan.to_dict(),
                "trace_id": trace.trace_id,
                "langfuse_url": trace.langfuse_url,
            },
        )


def _serialize_interrupt(payload: Any) -> Any:
    try:
        if isinstance(payload, (list, tuple)) and payload:
            first = payload[0]
            return getattr(first, "value", first)
        return getattr(payload, "value", payload)
    except Exception:  # noqa: BLE001
        return str(payload)
