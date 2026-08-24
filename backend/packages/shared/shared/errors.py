"""跨服务错误类型：阶段失败携带稳定 error_code，供编排层落库与告警分类。"""

from __future__ import annotations

from shared.schemas import RagErrorCode


class StageError(Exception):
    """RAG 阶段内可识别失败；error_code 必填，hint 可选。"""

    def __init__(self, code: RagErrorCode, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint
