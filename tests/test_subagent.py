"""子代理测试：隔离 thread、受限工具集、深度限制、超时与结果合并。"""

from __future__ import annotations

import asyncio
import json

import pytest
from agent_core.runtime import AgentRuntime
from agent_core.tools.registry import ToolRegistry
from shared.config import settings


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
        "usage": {"prompt_tokens": 100, "completion_tokens": 40},
    }


def _text_resp(text: str, prompt: int = 10, completion: int = 20) -> dict:
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
    }


class _FakeHit:
    def __init__(self, chunk_id: str) -> None:
        self.chunk_id = chunk_id
        self.doc_id = f"doc-{chunk_id}"
        self.source = f"{chunk_id}.md"
        self.text = "冻结窗口内容"
        self.score = 0.9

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
        self.hits = [_FakeHit("c-1"), _FakeHit("c-2")]


class _FakeRetriever:
    async def retrieve(self, query: str, *, scope=None):
        return _R(query)


class ParentChildLLM:
    """父/子共用 LLM：凭工具目录中是否含 spawn_subagent 区分层级。"""

    def __init__(self) -> None:
        self.child_tool_names: list[list[str]] = []
        self.child_user_contents: list[str] = []
        self.child_delay = 0.0

    async def chat(self, messages, **kwargs):
        schemas = kwargs.get("tools") or []
        names = [s["function"]["name"] for s in schemas]
        is_child = "spawn_subagent" not in names
        has_tool_results = any(m.get("role") == "tool" for m in messages)
        if is_child:
            self.child_tool_names.append(names)
            for m in messages:
                if m.get("role") == "user":
                    self.child_user_contents.append(str(m.get("content")))
            if self.child_delay:
                await asyncio.sleep(self.child_delay)
            if not has_tool_results:
                return _call_resp("child-c1", "retrieve", {"query": "A库政策"})
            return _text_resp("子代理结论：冻结窗口为周五18点起。", prompt=200, completion=80)

        if not has_tool_results:
            return _call_resp(
                "p1", "spawn_subagent", {"goal": "检索A库并总结冻结政策", "tools": ["retrieve"]}
            )
        return _text_resp("父级汇总完成", prompt=50, completion=30)

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


def _runtime(llm) -> AgentRuntime:
    return AgentRuntime(
        llm=llm,
        tools=ToolRegistry(retriever=_FakeRetriever()),
        skills=None,
        prompt_provider=None,
    )


@pytest.mark.asyncio
async def test_spawn_subagent_isolation_and_merge():
    """嵌套派生：子 transcript 不含 meta 工具、引用合并、用量计入。"""
    llm = ParentChildLLM()
    runtime = _runtime(llm)

    events = []
    async for ev in runtime.run_stream(message="帮我查A库政策", strategy=None, fixed_policy="react"):
        events = [*events, ev]

    types = [e.type for e in events]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    assert "agent_started" in types and "agent_finished" in types
    assert "tool_call" in types and "tool_result" in types

    finished = next(e for e in events if e.type == "run_finished")
    # 子代理引用合并进父 run（去重）
    chunk_ids = {c.get("chunk_id") for c in finished.data["citations"]}
    assert {"c-1", "c-2"} <= chunk_ids
    # 用量聚合含子代理（子 200+80，父自身 ≥50+30）
    usage = finished.data["usage"]
    assert usage["prompt_tokens"] >= 250
    assert usage["completion_tokens"] >= 110

    # 子代理工具目录不含任何 meta 工具（深度 1 硬限制）
    assert llm.child_tool_names, "child should have been invoked"
    for names in llm.child_tool_names:
        assert "spawn_subagent" not in names
        assert "activate_skill" not in names
        assert "list_skills" not in names

    # 子 transcript 不含父会话消息：user 内容只应有 goal 与执行提示
    for content in llm.child_user_contents:
        assert "帮我查A库政策" not in content
    assert any("检索A库并总结" in c for c in llm.child_user_contents)


@pytest.mark.asyncio
async def test_spawn_depth_guard_rejects_nesting():
    """二次嵌套被拒：error_code=subagent_depth 且不真实执行。"""
    llm = ParentChildLLM()
    runtime = _runtime(llm)
    result = await runtime.tools.call(
        "spawn_subagent",
        {"goal": "再嵌套一层"},
        state={"depth": 1, "unlocked_tools": []},
        call_id="deep-1",
    )
    assert result["ok"] is False
    assert result["error_code"] == "subagent_depth"


@pytest.mark.asyncio
async def test_spawn_timeout_returns_failure(monkeypatch):
    """子代理超时以失败结果返回父循环，父 run 不失败。"""
    monkeypatch.setattr(settings, "subagent_timeout_sec", 0.05)
    llm = ParentChildLLM()
    llm.child_delay = 0.4
    runtime = _runtime(llm)

    events = []
    async for ev in runtime.run_stream(message="慢任务", strategy=None, fixed_policy="react"):
        events = [*events, ev]

    finished = next((e for e in events if e.type == "run_finished"), None)
    assert finished is not None, "父 run 不应失败"
    tool_results = [e for e in events if e.type == "tool_result"]
    assert tool_results  # spawn_subagent 调用有结果回灌（超时失败结果）
    assert finished.data["status"] == "succeeded"
    # 直接验证注册的 handler 行为：超时以 ok:false / subagent_timeout 返回
    direct = await runtime.tools.call(
        "spawn_subagent", {"goal": "慢"}, state={"depth": 0, "unlocked_tools": []}, call_id="slow-1"
    )
    assert direct["ok"] is False
    assert direct["error_code"] == "subagent_timeout"


@pytest.mark.asyncio
async def test_child_tool_whitelist_intersects_unlocked():
    """子代理可用工具 = 入参白名单 ∩ 父级已解锁。"""
    llm = ParentChildLLM()
    runtime = _runtime(llm)

    captured: dict = {}
    original_run_stream = runtime.run_stream

    def _spy_run_stream(**kwargs):
        captured["forced_unlocked"] = kwargs.get("forced_unlocked")
        return original_run_stream(**kwargs)

    # 拦截 spawn handler → run_stream 的 forced_unlocked 传参
    import agent_core.harness.subagent as subagent_mod

    async def _fake_child(runtime_arg, **kwargs):
        captured["forced_unlocked"] = kwargs.get("child_unlocked")
        return {"ok": True, "answer": "done", "citations": [], "usage": {}}

    original_run_child = subagent_mod._run_child
    subagent_mod._run_child = _fake_child
    try:
        result = await runtime.tools.call(
            "spawn_subagent",
            {"goal": "x", "tools": ["web_search", "http_get"]},
            state={"depth": 0, "unlocked_tools": ["web_search", "retrieve"]},
            call_id="w-1",
        )
    finally:
        subagent_mod._run_child = original_run_child

    assert result["ok"] is True
    # 白名单 {web_search, http_get} ∩ 已解锁 {web_search, retrieve} = {web_search}
    assert captured["forced_unlocked"] == ["web_search"]
