"""Plan-and-Execute DAG 调度测试。"""

from __future__ import annotations

import asyncio

import pytest
from agent_core.strategies.plan_execute import _parse_plan, build_plan_execute_graph
from agent_core.tools.registry import ToolRegistry


def test_parse_plan_preserves_independent_tasks_and_dependencies():
    tasks = _parse_plan(
        '{"tasks":[{"id":"research","task":"检索资料","depends_on":[]},'
        '{"id":"calculate","task":"计算 2+2","depends_on":[]},'
        '{"id":"report","task":"汇总报告","depends_on":["research","calculate"]}]}',
        "fallback",
    )

    assert [task["id"] for task in tasks] == ["research", "calculate", "report"]
    assert tasks[0]["depends_on"] == []
    assert tasks[1]["depends_on"] == []
    assert tasks[2]["depends_on"] == ["research", "calculate"]


class _DAGLLM:
    def __init__(self) -> None:
        self.in_flight = 0
        self.max_in_flight = 0
        self.executed: list[str] = []

    async def chat(self, messages, **kwargs):
        system = messages[0]["content"]
        if "任务规划器" in system:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"tasks":['
                                '{"id":"research","task":"检索资料","depends_on":[]},'
                                '{"id":"calculate","task":"计算 2+2","depends_on":[]},'
                                '{"id":"report","task":"汇总报告","depends_on":'
                                '["research","calculate"]}]}'
                            )
                        }
                    }
                ]
            }
        if "正在执行多步计划" in system:
            user = messages[1]["content"]
            task = user.split("当前任务: ", 1)[1].split("\n", 1)[0]
            self.executed.append(task)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                await asyncio.sleep(0.05)
            finally:
                self.in_flight -= 1
            return {"choices": [{"message": {"content": f"完成 {task}"}}]}
        if "答案审查员" in system:
            return {"choices": [{"message": {"content": '{"pass": true}'}}]}
        return {"choices": [{"message": {"content": "ok"}}]}

    async def chat_stream(self, messages, **kwargs):
        yield "最终汇总"


@pytest.mark.asyncio
async def test_plan_execute_runs_ready_tasks_in_parallel_then_unblocks_dependents():
    llm = _DAGLLM()
    graph = build_plan_execute_graph(llm=llm, tools=ToolRegistry(), checkpointer=None)

    output = await graph.ainvoke(
        {
            "message": "生成报告",
            "strategy": "plan_execute",
            "enable_rag": False,
            "routing": {},
            "thoughts": [],
            "plan_steps": [],
            "plan_tasks": {},
            "current_plan_task": None,
            "plan_completed": [],
            "plan_results": {},
            "plan_context_parts": {},
            "plan_citation_parts": {},
            "current_step": 0,
            "tool_history": [],
            "context": "",
            "citations": [],
            "final_answer": "",
            "unlocked_tools": [],
            "skill_instructions": [],
            "done": False,
        }
    )

    assert llm.max_in_flight == 2
    assert llm.executed[-1] == "汇总报告"
    assert output["plan_completed"] == ["research", "calculate", "report"]
    assert output["final_answer"] == "最终汇总"
