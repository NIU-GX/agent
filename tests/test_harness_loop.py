"""harness 统一主循环测试：两轮工具调用、并行执行、停止条件、非法参数回灌。"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from agent_core.harness.graph import FORCE_FINISH_TEXT, build_harness_graph
from agent_core.policies import ReactPolicy
from agent_core.tools.registry import ToolRegistry
from shared.config import settings


class ScriptedLLM:
    """脚本化响应队列：按调用次序返回预置 OpenAI 风格响应。"""

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def chat(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if not self.responses:
            return {"choices": [{"message": {"content": "兜底回答"}}], "usage": {}}
        resp = self.responses.pop(0)
        return json.loads(json.dumps(resp))  # 深拷贝

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


def _tool_call_resp(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": None,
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
        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
    }


def _text_resp(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 20}}


def _initial_state(question: str) -> dict:
    return {
        "messages": [{"role": "user", "content": question}],
        "goal": question,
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
        "thoughts": [],
        "enable_rag": False,
        "unlocked_tools": [],
        "skill_instructions": [],
        "agents": [],
        "depth": 0,
        "thread_id": "t-test",
    }


def _registry_with_sleep_tools() -> ToolRegistry:
    tools = ToolRegistry()

    async def _sleeper_a(args):
        await asyncio.sleep(0.1)
        return {"ok": True, "which": "a"}

    async def _sleeper_b(args):
        await asyncio.sleep(0.1)
        return {"ok": True, "which": "b"}

    async def _sleeper_c(args):
        await asyncio.sleep(0.1)
        return {"ok": True, "which": "c"}

    tools.register("sleep_a", {"type": "function", "function": {"name": "sleep_a", "parameters": {}}}, _sleeper_a, tier="core")
    tools.register("sleep_b", {"type": "function", "function": {"name": "sleep_b", "parameters": {}}}, _sleeper_b, tier="core")
    tools.register("sleep_c", {"type": "function", "function": {"name": "sleep_c", "parameters": {}}}, _sleeper_c, tier="core")
    return tools


@pytest.mark.asyncio
async def test_two_tool_rounds_then_final_text():
    """首轮 2 个 tool_calls、次轮 1 个、第三轮纯文本 → 三轮终结。"""
    llm = ScriptedLLM(
        [
            _tool_call_resp("c1", "calculator", {"expression": "1+1"}),
            _tool_call_resp("c2", "calculator", {"expression": "2+2"}),
            _tool_call_resp("c3", "calculator", {"expression": "3+3"}),
            _text_resp("最终答案是 12"),
        ]
    )
    graph = build_harness_graph(llm=llm, tools=ToolRegistry(), policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("计算"))

    assert out["done"] is True
    assert out["final_answer"] == "最终答案是 12"
    assert out["iterations"] == 3
    roles = [m["role"] for m in out["messages"]]
    # user + (assistant(tool_calls)+tool)×3 + assistant(终答)
    assert roles.count("assistant") == 4
    assert roles.count("tool") == 3
    tool_ids = [m["tool_call_id"] for m in out["messages"] if m["role"] == "tool"]
    assert tool_ids == ["c1", "c2", "c3"]
    assert out["usage"]["prompt_tokens"] == 310
    assert out["usage"]["completion_tokens"] == 170


@pytest.mark.asyncio
async def test_no_tool_call_finishes_in_one_step():
    llm = ScriptedLLM([_text_resp("直接回答")])
    graph = build_harness_graph(llm=llm, tools=ToolRegistry(), policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("你好"))
    assert out["done"] is True and out["final_answer"] == "直接回答"
    assert out["iterations"] == 0
    assert not any(m["role"] == "tool" for m in out["messages"])


@pytest.mark.asyncio
async def test_max_iterations_force_finish():
    settings.agent_max_iterations = 2
    try:
        llm = ScriptedLLM([_tool_call_resp(f"c{i}", "calculator", {"expression": "1+1"}) for i in range(5)])
        graph = build_harness_graph(llm=llm, tools=ToolRegistry(), policy=ReactPolicy(), checkpointer=None)
        out = await graph.ainvoke(_initial_state("无限循环"))
        assert out["done"] is True
        assert out["final_answer"] == FORCE_FINISH_TEXT
        assert out["iterations"] == 2
        assert any("max_iterations" in t for t in out["thoughts"])
    finally:
        settings.agent_max_iterations = 8


def _multi_call_resp(calls: list[tuple[str, str, dict]]) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": cid,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(args, ensure_ascii=False),
                            },
                        }
                        for cid, name, args in calls
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 30, "completion_tokens": 10},
    }


@pytest.mark.asyncio
async def test_parallel_tools_wall_clock_and_order():
    """单步 3 个各 100ms 的只读工具并行执行：墙钟接近单工具耗时，结果按调用顺序回灌。"""
    llm = ScriptedLLM(
        [
            _multi_call_resp(
                [
                    ("p1", "sleep_a", {}),
                    ("p2", "sleep_b", {}),
                    ("p3", "sleep_c", {}),
                ]
            ),
            _text_resp("完成"),
        ]
    )
    graph = build_harness_graph(llm=llm, tools=_registry_with_sleep_tools(), policy=ReactPolicy(), checkpointer=None)

    started = time.perf_counter()
    out = await graph.ainvoke(_initial_state("并行"))
    elapsed = time.perf_counter() - started

    assert elapsed < 0.25, f"parallel execution took {elapsed:.3f}s"
    results = [json.loads(m["content"])["which"] for m in out["messages"] if m["role"] == "tool"]
    assert results == ["a", "b", "c"]
    assert out["iterations"] == 1


@pytest.mark.asyncio
async def test_single_tool_exception_does_not_poison_batch():
    """并行批次中第 2 个工具抛异常 → 其余正常回灌，异常转 ok:false，循环继续。"""
    tools = ToolRegistry()

    async def _ok(args):
        await asyncio.sleep(0.02)
        return {"ok": True, "which": "good"}

    async def _boom(args):
        raise RuntimeError("exploded")

    tools.register("good_tool", {"type": "function", "function": {"name": "good_tool", "parameters": {}}}, _ok, tier="core")
    tools.register("good_tool2", {"type": "function", "function": {"name": "good_tool2", "parameters": {}}}, _ok, tier="core")
    tools.register("bad_tool", {"type": "function", "function": {"name": "bad_tool", "parameters": {}}}, _boom, tier="core")

    llm = ScriptedLLM(
        [
            _multi_call_resp(
                [
                    ("x1", "good_tool", {}),
                    ("x2", "bad_tool", {}),
                    ("x3", "good_tool2", {}),
                ]
            ),
            _text_resp("已处理异常"),
        ]
    )
    graph = build_harness_graph(llm=llm, tools=tools, policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("混合"))

    msgs_by_id = {m["tool_call_id"]: json.loads(m["content"]) for m in out["messages"] if m["role"] == "tool"}
    assert msgs_by_id["x1"]["ok"] is True
    assert msgs_by_id["x3"]["ok"] is True
    assert msgs_by_id["x2"]["ok"] is False
    assert msgs_by_id["x2"]["error_code"] == "tool_exception"
    assert out["final_answer"] == "已处理异常"
    # 回灌顺序与调用顺序一致
    order = [m["tool_call_id"] for m in out["messages"] if m["role"] == "tool"]
    assert order == ["x1", "x2", "x3"]


@pytest.mark.asyncio
async def test_invalid_json_arguments_replayed_for_fix():
    """非法 JSON 参数不真实执行，回灌 invalid_json_arguments/fixable 结果供模型修复。"""
    tools = ToolRegistry()
    executed: list[str] = []

    async def _calc(args):
        executed.append(str(args))
        return {"ok": True, "result": 2}

    tools.register("calculator", {"type": "function", "function": {"name": "calculator", "parameters": {}}}, _calc, tier="core")

    bad = _tool_call_resp("b1", "calculator", {})
    bad["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = "{not-json"

    llm = ScriptedLLM([bad, _tool_call_resp("b2", "calculator", {"expression": "1+1"}), _text_resp("修好了")])
    graph = build_harness_graph(llm=llm, tools=tools, policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("坏参数"))

    # b1 未真实执行（executed 只含 b2 的参数）
    assert executed == ["{'expression': '1+1'}"]
    msgs_by_id = {m["tool_call_id"]: m for m in out["messages"] if m["role"] == "tool"}
    bad_payload = json.loads(msgs_by_id["b1"]["content"])
    assert bad_payload["ok"] is False
    assert bad_payload["error_code"] == "invalid_json_arguments"
    assert bad_payload["fixable"] is True
    assert out["final_answer"] == "修好了"


@pytest.mark.asyncio
async def test_sequential_webhook_tool_runs_alone_in_wave(monkeypatch):
    """写类 webhook 工具标串行：与并行工具同批时不并发执行。"""
    tools = ToolRegistry()
    overlap = {"in_flight": 0, "max": 0}

    async def _slow(args):
        overlap["in_flight"] += 1
        overlap["max"] = max(overlap["max"], overlap["in_flight"])
        await asyncio.sleep(0.05)
        overlap["in_flight"] -= 1
        return {"ok": True}

    async def _fast(args):
        return {"ok": True}

    tools.register("fast_read", {"type": "function", "function": {"name": "fast_read", "parameters": {}}}, _fast, tier="core")
    tools.register_webhook(
        "post_hook",
        description="写操作",
        webhook_url="https://example.com/hook",
        webhook_method="POST",
        timeout_sec=5,
    )
    monkeypatch.setattr(tools, "_call_webhook", _slow)

    llm = ScriptedLLM(
        [
            _tool_call_resp("w1", "post_hook", {}),
            _tool_call_resp("w2", "fast_read", {}),
            _text_resp("ok"),
        ]
    )
    graph = build_harness_graph(llm=llm, tools=tools, policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("串行"))

    # webhook 与 fast_read 不同波执行：无并发重叠
    assert overlap["max"] <= 1
    order = [m["tool_call_id"] for m in out["messages"] if m["role"] == "tool"]
    assert order == ["w1", "w2"]


@pytest.mark.asyncio
async def test_plan_policy_without_hitl_continues_execution():
    """plan 策略无 HITL：计划首步后经 plan_continue 回环执行，不因无 tool_calls 终结。"""
    from agent_core.policies import PlanPolicy

    llm = ScriptedLLM(
        [
            _text_resp("1. 计算 2+2\n2. 汇总作答"),  # 首步：纯计划文本
            _tool_call_resp("pc1", "calculator", {"expression": "2+2"}),
            _text_resp("计划执行完成，结果是 4"),
        ]
    )
    graph = build_harness_graph(llm=llm, tools=ToolRegistry(), policy=PlanPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("两步任务"))

    assert out["done"] is True
    assert out["final_answer"] == "计划执行完成，结果是 4"
    assert out["plan_steps"] == ["计算 2+2", "汇总作答"]
    assert out["iterations"] == 1
    roles = [m["role"] for m in out["messages"]]
    # user + assistant(计划) + user(ack) + assistant(tool_calls) + tool + assistant(终答)
    assert roles == ["user", "assistant", "user", "assistant", "tool", "assistant"]


@pytest.mark.asyncio
async def test_llm_failure_writes_error_state():
    class _BoomLLM:
        async def chat(self, messages, **kwargs):
            raise RuntimeError("llm down")

        async def chat_stream(self, messages, **kwargs):
            yield ""

    graph = build_harness_graph(llm=_BoomLLM(), tools=ToolRegistry(), policy=ReactPolicy(), checkpointer=None)
    out = await graph.ainvoke(_initial_state("问题"))
    assert out["done"] is True
    assert "模型服务暂时不可用" in str(out["error"])
