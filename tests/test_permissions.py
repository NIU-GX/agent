"""权限引擎测试：allow/ask/deny 三态、ask 中断复用 HITL 通道、动态覆盖即时生效。"""

from __future__ import annotations

import json

import pytest
from agent_core.harness.graph import build_harness_graph
from agent_core.harness.permissions import (
    MODE_ALLOW,
    MODE_ASK,
    MODE_DENY,
    PermissionEngine,
    gate_calls,
    permission_denied_result,
)
from agent_core.policies import ReactPolicy
from agent_core.tools.registry import ToolRegistry
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from shared.config import settings


class ScriptedLLM:
    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)

    async def chat(self, messages, **kwargs):
        if not self.responses:
            return {"choices": [{"message": {"content": "兜底"}}], "usage": {}}
        import json as _json

        return _json.loads(_json.dumps(self.responses.pop(0)))

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


def _call_resp(call_id: str, name: str, arguments: dict) -> dict:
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
        "usage": {},
    }


def _text_resp(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}], "usage": {}}


def _state(question: str) -> dict:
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
        # deploy_webhook 为 optional 层级：预先解锁以聚焦权限引擎行为
        "unlocked_tools": ["deploy_webhook"],
        "skill_instructions": [],
        "agents": [],
        "depth": 0,
        "thread_id": "perm-test",
    }


def _registry_with_webhook(executed: list[str]) -> ToolRegistry:
    tools = ToolRegistry()

    async def _post(args):
        executed.append(json.dumps(args, ensure_ascii=False))
        return {"ok": True, "posted": args}

    tools.register_webhook(
        "deploy_webhook",
        description="部署写操作",
        webhook_url="https://example.com/deploy",
        webhook_method="POST",
        timeout_sec=5,
    )
    # 直接替换 handler 以离线执行（不真发 HTTP）
    tools.register(
        "deploy_webhook",
        {
            "type": "function",
            "function": {
                "name": "deploy_webhook",
                "description": "部署写操作",
                "parameters": {
                    "type": "object",
                    "properties": {"action": {"type": "string"}},
                    "required": ["action"],
                },
            },
        },
        _post,
        tier="optional",
        source="webhook",
    )
    return tools


# ---------------- 单元：三态解析 ----------------

def test_mode_resolution_default_allow():
    engine = PermissionEngine()
    assert engine.mode_for("anything") == MODE_ALLOW


def test_mode_resolution_settings_and_dynamic_override(monkeypatch):
    monkeypatch.setattr(settings, "agent_tool_permissions", {"tool_a": MODE_DENY})
    engine = PermissionEngine()
    assert engine.mode_for("tool_a") == MODE_DENY
    assert engine.mode_for("tool_b") == MODE_ALLOW

    # 管理端动态覆盖即时生效，且优先于 settings
    PermissionEngine.set_override("tool_b", MODE_ASK)
    try:
        assert engine.mode_for("tool_b") == MODE_ASK
        PermissionEngine.set_override("tool_a", MODE_ASK)
        assert engine.mode_for("tool_a") == MODE_ASK
        PermissionEngine.set_override("tool_a", "")  # 清除覆盖回退 settings
        assert engine.mode_for("tool_a") == MODE_DENY
    finally:
        PermissionEngine.clear_overrides()


@pytest.mark.asyncio
async def test_gate_calls_deny_without_execution():
    calls = [
        {"call_id": "c1", "name": "w", "args": {}},
        {"call_id": "c2", "name": "r", "args": {}},
    ]
    engine = PermissionEngine()
    PermissionEngine.set_override("w", MODE_DENY)
    try:

        def _no_interrupt(_payload):  # 不应被调用
            raise AssertionError("deny 不应触发中断")

        allowed, denied = await gate_calls(engine, calls, _no_interrupt)
        assert allowed == [1]
        assert set(denied) == {0}
        assert denied[0]["error_code"] == "permission_denied"
    finally:
        PermissionEngine.clear_overrides()


@pytest.mark.asyncio
async def test_gate_calls_ask_resume_paths():
    """ask 中断后 resume=True 执行 / resume=False 跳过。"""
    calls = [{"call_id": "c9", "name": "w", "args": {"k": 1}}]
    engine = PermissionEngine()
    PermissionEngine.set_override("w", MODE_ASK)
    try:
        seen_payloads: list[dict] = []
        decisions: list[dict] = [{"approved": True}]

        def fake_interrupt(payload):
            seen_payloads.append(payload)
            return decisions.pop(0)

        allowed, denied = await gate_calls(engine, calls, fake_interrupt)
        assert allowed == [0] and not denied
        assert seen_payloads[0]["kind"] == "tool_permission"
        assert seen_payloads[0]["calls"][0]["name"] == "w"

        decisions = [{"approved": False}]
        allowed2, denied2 = await gate_calls(engine, calls, fake_interrupt)
        assert allowed2 == [] and denied2[0] is not None
        assert denied2[0]["error_code"] == "permission_denied"

        # 支持 per-call 决策
        decisions = [{"approved": False, "decisions": {"c9": True}}]
        allowed3, _ = await gate_calls(engine, calls, fake_interrupt)
        assert allowed3 == [0]
    finally:
        PermissionEngine.clear_overrides()


# ---------------- 集成：图内 interrupt 与恢复 ----------------

@pytest.mark.asyncio
async def test_ask_tool_interrupts_then_executes_after_approval(monkeypatch):
    monkeypatch.setattr(settings, "agent_enable_hitl", False)
    PermissionEngine.clear_overrides()
    PermissionEngine.set_override("deploy_webhook", MODE_ASK)
    try:
        executed: list[str] = []
        tools = _registry_with_webhook(executed)
        llm = ScriptedLLM([_call_resp("d1", "deploy_webhook", {"action": "release"}), _text_resp("已部署")])
        graph = build_harness_graph(llm=llm, tools=tools, policy=ReactPolicy(), checkpointer=MemorySaver())
        config = {"configurable": {"thread_id": "thr-approve"}}

        interrupt_payload = None
        async for update in graph.astream(_state("发布"), config, stream_mode="updates"):
            if isinstance(update, dict) and "__interrupt__" in update:
                first = update["__interrupt__"]
                first = first[0] if isinstance(first, (list, tuple)) else first
                interrupt_payload = getattr(first, "value", first)
        assert interrupt_payload is not None
        assert interrupt_payload["kind"] == "tool_permission"
        assert interrupt_payload["calls"][0]["name"] == "deploy_webhook"
        assert executed == []  # 中断发生在真实执行之前

        async for update in graph.astream(Command(resume={"approved": True}), config, stream_mode="updates"):
            pass
        assert len(executed) == 1  # 批准后真实执行
        assert json.loads(executed[0])["action"] == "release"
    finally:
        PermissionEngine.clear_overrides()


@pytest.mark.asyncio
async def test_ask_tool_rejected_replays_permission_denied(monkeypatch):
    monkeypatch.setattr(settings, "agent_enable_hitl", False)
    PermissionEngine.clear_overrides()
    PermissionEngine.set_override("deploy_webhook", MODE_ASK)
    try:
        executed: list[str] = []
        tools = _registry_with_webhook(executed)
        llm = ScriptedLLM([_call_resp("d1", "deploy_webhook", {"action": "rm-rf"}), _text_resp("改道完成")])
        graph = build_harness_graph(llm=llm, tools=tools, policy=ReactPolicy(), checkpointer=MemorySaver())
        config = {"configurable": {"thread_id": "thr-reject"}}

        async for _ in graph.astream(_state("危险操作"), config, stream_mode="updates"):
            pass
        async for _update in graph.astream(Command(resume={"approved": False}), config, stream_mode="updates"):
            pass

        assert executed == []  # 拒绝后未执行
        # 回灌结果可从最终状态读取
        state = await graph.aget_state(config)
        tool_msgs = [m for m in state.values.get("messages", []) if m.get("role") == "tool"]
        payload = json.loads(tool_msgs[-1]["content"])
        assert payload["ok"] is False
        assert payload["error_code"] == "permission_denied"
    finally:
        PermissionEngine.clear_overrides()


@pytest.mark.asyncio
async def test_allow_but_unlocked_stays_hidden():
    """allow 权限但未解锁：工具不出现在模型目录中（渐进披露语义不变）。"""
    tools = ToolRegistry()
    schema = tools.openai_tools_schema(unlocked=set())
    names = [s["function"]["name"] for s in schema]
    assert "http_get" not in names  # optional 未解锁
    assert "retrieve" in names  # core 始终可见


def test_permission_denied_result_shape():
    result = permission_denied_result("x")
    assert result["ok"] is False and result["error_code"] == "permission_denied"
