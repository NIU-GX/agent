"""Harness 底座：统一 loop / 事件投影 / 上下文管理 / 权限 / 子代理。

组件层为框架无关的纯 Python 模块；仅 graph.py 依赖 LangGraph。
"""

from __future__ import annotations

from agent_core.harness.context import ContextManager
from agent_core.harness.events import EventProjector
from agent_core.harness.permissions import PermissionEngine

__all__ = ["ContextManager", "EventProjector", "PermissionEngine"]
