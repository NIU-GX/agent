"""AgentRuntime v2 事件流测试：run_stream 产出 v2 事件、失败路径与 HITL 中断。"""

from __future__ import annotations

import json

import pytest
from agent_core.runtime import AgentRuntime
from agent_core.tools.registry import ToolRegistry
from langgraph.checkpoint.memory import MemorySaver
from shared.config import settings


def _call_resp(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": "需要检索",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        }
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 40},
    }


def _text_resp(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 20}}


class _FakeHit:
    def __init__(self) -> None:
        self.chunk_id = "ck-1"
        self.doc_id = "doc-1"
        self.source = "a.md"
        self.text = "内容"
        self.score = 0.8

    def model_dump(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "source": self.source,
            "text": self.text,
            "score": self.score,
        }


class _R:
    def __init__(self, query: str) -> None:
        self.context_text = f"ctx:{query}"
        self.hits = [_FakeHit()]


class _Retriever:
    async def retrieve(self, query: str, *, scope=None):
        return _R(query)


class ScriptedLLM:
    def __init__(self, responses) -> None:
        self.responses = list(responses)

    async def chat(self, messages, **kwargs):
        if not self.responses:
            return _text_resp("兜底")
        import json as _json

        return _json.loads(_json.dumps(self.responses.pop(0)))

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


class BoomLLM:
    async def chat(self, messages, **kwargs):
        raise RuntimeError("gateway exploded")

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


def _runtime(llm) -> AgentRuntime:
    return AgentRuntime(llm=llm, tools=ToolRegistry(retriever=_Retriever()))


async def _collect(agen):
    events = []
    async for ev in agen:
        events.append(ev)
    return events


@pytest.mark.asyncio
async def test_run_stream_v2_event_sequence_with_tool_and_citation():
    """完整事件序列：run_started → thought/tool_call/tool_result/citation → message_delta → run_finished。"""
    llm = ScriptedLLM([_call_resp("r1", "retrieve", {"query": "政策"}), _text_resp("最终回答内容")])
    runtime = _runtime(llm)
    events = await _collect(
        runtime.run_stream(message="查政策", strategy=None, fixed_policy="react")
    )

    types = [e.type for e in events]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    assert "tool_call" in types and "tool_result" in types
    assert types.index("tool_call") < types.index("tool_result")

    started = events[0]
    for key in ("run_id", "session_id", "strategy", "trace_id", "activated_skills"):
        assert key in started.data
    # 不再有任何旧事件类型 / skill 瞬时事件
    legacy = {"token", "tool_start", "tool_end", "intent", "strategy", "final", "error", "hitl"}
    assert not (set(types) & legacy)

    tool_call = next(e for e in events if e.type == "tool_call")
    tool_result = next(e for e in events if e.type == "tool_result")
    assert tool_call.data["call_id"] == tool_result.data["call_id"] == "r1"
    assert tool_result.data["ok"] is True

    citation = next(e for e in events if e.type == "citation")
    assert citation.data["citations"]

    deltas = "".join(e.data.get("text", "") for e in events if e.type == "message_delta")
    assert "最终回答内容" in deltas

    finished = events[-1]
    assert finished.data["answer"] == "最终回答内容"
    assert finished.data["status"] == "succeeded"
    usage = finished.data["usage"]
    assert usage["steps"] == 1 and usage["compactions"] == 0
    assert usage["prompt_tokens"] >= 100 and usage["completion_tokens"] >= 60
    assert finished.data["citations"]


@pytest.mark.asyncio
async def test_run_failed_event_on_llm_error():
    runtime = _runtime(BoomLLM())
    events = await _collect(runtime.run_stream(message="x", strategy=None, fixed_policy="react"))
    types = [e.type for e in events]
    assert "run_failed" in types
    failed = next(e for e in events if e.type == "run_failed")
    assert "模型服务暂时不可用" in failed.data["message"]
    assert failed.data["run_id"]
    assert "run_finished" not in types


@pytest.mark.asyncio
async def test_release_runtime_applies_model_instructions_and_allowed_tools():
    class RecordingLLM(ScriptedLLM):
        def __init__(self, responses) -> None:
            super().__init__(responses)
            self.calls = []

        async def chat(self, messages, **kwargs):
            self.calls.append({"messages": messages, "kwargs": kwargs})
            return await super().chat(messages, **kwargs)

    llm = RecordingLLM(
        [_call_resp("release-call", "release_tool", {}), _text_resp("release answer")]
    )
    tools = ToolRegistry(retriever=_Retriever())

    async def release_tool(_arguments):
        return {"ok": True, "source": "release"}

    tools.register(
        "release_tool",
        {
            "type": "function",
            "function": {"name": "release_tool", "description": "release only", "parameters": {}},
        },
        release_tool,
        tier="optional",
    )
    runtime = AgentRuntime(llm=llm, tools=tools)
    events = await _collect(
        runtime.run_stream(
            message="run configured agent",
            fixed_policy="react",
            forced_unlocked=["release_tool"],
            runtime_instructions=["Only answer from the approved release."],
            model="release-model",
        )
    )

    assert any(event.type == "tool_result" for event in events)
    assert all(call["kwargs"]["model"] == "release-model" for call in llm.calls)
    assert "Only answer from the approved release." in llm.calls[0]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_plan_hitl_interrupt_emits_hitl_required(monkeypatch):
    monkeypatch.setattr(settings, "agent_enable_hitl", True)
    llm = ScriptedLLM([_text_resp("1. 检索资料\n2. 汇总作答")])
    runtime = AgentRuntime(llm=llm, tools=ToolRegistry(retriever=_Retriever()))
    runtime._checkpointer = MemorySaver()

    events = await _collect(
        runtime.run_stream(message="复杂任务", strategy=None, fixed_policy="plan")
    )
    types = [e.type for e in events]
    assert "hitl_required" in types
    hitl = next(e for e in events if e.type == "hitl_required")
    assert hitl.data["kind"] == "plan_approval"
    payload = hitl.data["payload"]
    assert len(payload["plan_steps"]) == 2
    assert "run_finished" not in types

    # 恢复（批准）后继续执行
    resume_events = await _collect(
        runtime.run_stream(
            message="复杂任务",
            strategy=None,
            fixed_policy="plan",
            session_id=hitl.data["session_id"],
            resume_value={"approved": True},
        )
    )
    rtypes = [e.type for e in resume_events]
    assert rtypes[-1] == "run_finished"


@pytest.mark.asyncio
async def test_multi_agent_strategy_runs_through_plan_policy():
    """multi_agent 请求走 plan policy 且 spawn_subagent 对模型可见（5.2）。"""
    llm = ScriptedLLM([_text_resp("1. 派发子任务\n2. 汇总")])
    runtime = _runtime(llm)
    seen_tools: list[list[str]] = []

    original_chat = llm.chat

    async def spy_chat(messages, **kwargs):
        schemas = kwargs.get("tools") or []
        if schemas:
            seen_tools.append([s["function"]["name"] for s in schemas])
        return await original_chat(messages, **kwargs)

    llm.chat = spy_chat  # type: ignore[method-assign]

    from shared.schemas import AgentStrategy

    events = await _collect(
        runtime.run_stream(message="多角色任务", strategy=AgentStrategy.MULTI_AGENT)
    )
    types = [e.type for e in events]
    assert types[0] == "run_started"
    assert events[0].data["strategy"] == "multi_agent"
    assert seen_tools and "spawn_subagent" in seen_tools[0]
