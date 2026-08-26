"""SSE 事件模型 v2 投影器：transcript 增量 → 过程事件（单点出口）。

策略与循环节点不直接产出对外事件；全部过程事件经此投影：
- assistant 纯文本 → message_delta（终答，分句重放）或 thought（中间步）
- assistant.tool_calls → tool_call（按 call_id）；tool 消息 → tool_result
- 计划消息 → plan；spawn_subagent 调用 → agent_started / agent_finished
- 压缩 → context_compacted（由 runtime 在 compact 节点后调用）
运行级事件（run_started / run_finished / run_failed / hitl_required）由 runtime 层产出。
"""

from __future__ import annotations

import json
from typing import Any

from shared.schemas import ChatEvent

#: 子代理元工具名：其调用额外投影 agent_started / agent_finished
SUBAGENT_TOOL = "spawn_subagent"


def _ev(event_type: str, **data: Any) -> ChatEvent:
    return ChatEvent(type=event_type, data=data)


def chunk_text(text: str, *, min_len: int = 12) -> list[str]:
    """按句子边界切块重放（与旧 _stream_answer_tokens 行为一致）。"""
    if len(text) < 40:
        return [text] if text else []
    chunks: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in ("。", "！", "？", "\n", ".", "!", "?") and len(buf) >= min_len:
            chunks.append(buf)
            buf = ""
    if buf:
        chunks.append(buf)
    return chunks


def parse_plan_steps(content: str) -> list[str]:
    """从计划消息提取编号步骤行；无编号时整段作为单步。"""
    steps: list[str] = []
    for line in (content or "").splitlines():
        clean = line.strip()
        if not clean:
            continue
        for sep in (".", "、", "．", ")"):
            idx = clean.find(sep)
            head = clean[:idx].strip() if idx > 0 else ""
            if head.isdigit() and idx <= 4:
                clean = clean[idx + 1 :].strip()
                break
        if clean:
            steps.append(clean)
    return steps or ([content.strip()] if content and content.strip() else [])


class EventProjector:
    """按 transcript 增量产出 v2 过程事件；每个 run_stream 实例化一个。"""

    def __init__(self) -> None:
        self._seen = 0
        self._announced_calls: set[str] = set()
        self._pending: dict[str, str] = {}  # call_id -> tool name
        self._thoughts_seen = 0
        self._text_buffer_index: int | None = None
        self._last_citations_len = -1

    def skip_to(self, count: int) -> None:
        """把前 count 条消息标记为已投影（多轮会话 / 恢复时跳过历史）。"""
        self._seen = max(self._seen, int(count))

    # ---------------- transcript 增量 ----------------

    def project(self, messages: list[dict[str, Any]]) -> list[ChatEvent]:
        """投影新增消息。纯文本 assistant 先缓冲，待定性为终答/中间步后再发出。

        注：HITL 恢复重入时会重放一次未完成的 tool_call 事件；消费端按 call_id
        幂等配对（重复 tool_call 只会刷新既有条目），不产生孤儿或错配。
        """
        events: list[ChatEvent] = []
        total = len(messages)
        if total < self._seen:  # transcript 被压缩重写：由 resync 处理
            return events

        for idx in range(self._seen, total):
            msg = messages[idx]
            role = msg.get("role")
            if role == "assistant":
                calls = msg.get("tool_calls") or []
                if calls:
                    # 前面缓冲的文本被推翻：定性为中间步思考
                    self._flush_buffered_as_thought(messages, events)
                    content = str(msg.get("content") or "")
                    if content.strip():
                        events.append(_ev("thought", text=content))
                    for call in calls:
                        fn = call.get("function") or {}
                        name = str(fn.get("name") or "")
                        call_id = str(call.get("id") or "")
                        raw_args = fn.get("arguments")
                        try:
                            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                        except json.JSONDecodeError:
                            args = {"_raw": str(raw_args)[:500]}
                        self._announced_calls.add(call_id)
                        self._pending[call_id] = name
                        events.append(
                            _ev("tool_call", call_id=call_id, name=name, arguments=args)
                        )
                        if name == SUBAGENT_TOOL:
                            goal = ""
                            if isinstance(args, dict):
                                goal = str(args.get("goal") or "")
                            events.append(_ev("agent_started", agent="subagent", goal=goal))
                else:
                    # 纯文本：先缓冲（可能是终答，也可能被后续步骤推翻为中间思考）
                    self._text_buffer_index = idx
            elif role == "tool":
                call_id = str(msg.get("tool_call_id") or "")
                name = self._pending.pop(call_id, str(msg.get("name") or ""))
                ok, error_code = _parse_tool_result(msg.get("content"))
                events.append(
                    _ev(
                        "tool_result",
                        call_id=call_id,
                        name=name,
                        ok=ok,
                        **({"error_code": error_code} if error_code else {}),
                    )
                )
                if name == SUBAGENT_TOOL and call_id in self._announced_calls:
                    events.append(_ev("agent_finished", agent="subagent", ok=ok))

        self._seen = max(self._seen, total)
        return events

    def _flush_buffered_as_thought(
        self,
        messages: list[dict[str, Any]],
        events: list[ChatEvent],
    ) -> None:
        """缓冲文本被后续消息推翻：作为中间步 thought 发出。"""
        idx = self._text_buffer_index
        self._text_buffer_index = None
        if idx is None:
            return
        content = str(messages[idx].get("content") or "") if idx < len(messages) else ""
        if content.strip():
            events.append(_ev("thought", text=content))

    def finalize(self, final_answer: str) -> list[ChatEvent]:
        """run 终结：缓冲文本即最终答案，以 message_delta 分句重放。"""
        self._text_buffer_index = None
        return [
            _ev("message_delta", text=chunk)
            for chunk in chunk_text(final_answer)
        ]

    # ---------------- 计划 / 思考 / 引用 / 压缩 ----------------

    def project_plan(self, steps: list[str]) -> list[ChatEvent]:
        """计划首步：清空文本缓冲（该消息已定性为计划），发 plan 事件。"""
        self._text_buffer_index = None
        return [_ev("plan", steps=list(steps))] if steps else []

    def project_thoughts(self, thoughts: list[str]) -> list[ChatEvent]:
        events = [
            _ev("thought", text=str(t))
            for t in thoughts[self._thoughts_seen :]
        ]
        self._thoughts_seen = len(thoughts)
        return events

    def project_citations(self, citations: list[Any]) -> list[ChatEvent]:
        if not citations or len(citations) == self._last_citations_len:
            return []
        self._last_citations_len = len(citations)
        return [_ev("citation", citations=list(citations))]

    def project_compaction(
        self, *, before: int, after: int, dropped_messages: int
    ) -> list[ChatEvent]:
        return [
            _ev(
                "context_compacted",
                before=int(before),
                after=int(after),
                dropped_messages=int(dropped_messages),
            )
        ]

    # ---------------- 压缩重写后的对齐 ----------------

    def resync_after_compaction(self, messages: list[dict[str, Any]]) -> None:
        """compact 节点重写了 transcript：以新数组为基线，丢弃已不在场的 pending 调用。"""
        self._seen = len(messages)
        self._text_buffer_index = None
        present = {
            str(m.get("tool_call_id") or "")
            for m in messages
            if m.get("role") == "tool"
        }
        self._pending = {cid: name for cid, name in self._pending.items() if cid in present}


def _parse_tool_result(content: Any) -> tuple[bool, str | None]:
    try:
        data = json.loads(content) if isinstance(content, str) else (content or {})
    except json.JSONDecodeError:
        return True, None
    if not isinstance(data, dict):
        return True, None
    ok = bool(data.get("ok", True))
    error_code = data.get("error_code")
    return ok, str(error_code) if error_code else None
