"""MinIO 对象存储封装。"""

from __future__ import annotations

import asyncio
from typing import BinaryIO

from shared.config import settings
from shared.logging import get_logger

logger = get_logger(__name__)


class MinioObjectStore:
    """异步友好的同步客户端包装（minio SDK 为同步，放线程池亦可后续优化）。"""

    def __init__(self) -> None:
        from minio import Minio

        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        self.bucket = settings.minio_bucket
        self._ensure_bucket()
        self._ensure_chat_voice_lifecycle()

    def _ensure_bucket(self) -> None:
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)
            logger.info("created minio bucket=%s", self.bucket)

    def _ensure_chat_voice_lifecycle(self) -> None:
        """Raw Chat recordings expire while persistent transcript audit text remains."""
        from minio.commonconfig import ENABLED, Filter
        from minio.lifecycleconfig import Expiration, LifecycleConfig, Rule

        try:
            try:
                existing = self.client.get_bucket_lifecycle(self.bucket)
                rules = [
                    rule
                    for rule in existing.rules
                    if rule.rule_id != "expire-chat-voice-recordings"
                ]
            except Exception:  # noqa: BLE001
                rules = []
            rules.append(
                Rule(
                    ENABLED,
                    rule_filter=Filter(prefix="voice/chat/"),
                    rule_id="expire-chat-voice-recordings",
                    expiration=Expiration(days=settings.voice_transcript_retention_days),
                )
            )
            config = LifecycleConfig(
                rules
            )
            self.client.set_bucket_lifecycle(self.bucket, config)
        except Exception as exc:  # noqa: BLE001
            # Storage permission varies by deployment. The app remains available, but
            # operators receive a concrete warning before recordings accumulate.
            logger.warning("unable to configure Chat voice lifecycle: %s", exc)

    async def get_bytes(self, key: str) -> bytes:
        return await asyncio.to_thread(self._get_bytes, key)

    def _get_bytes(self, key: str) -> bytes:
        response = self.client.get_object(self.bucket, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        import io

        await self.put_file(key, io.BytesIO(data), len(data), content_type)

    async def put_file(
        self, key: str, data: BinaryIO, length: int, content_type: str = "application/octet-stream"
    ) -> None:
        await asyncio.to_thread(self._put_file, key, data, length, content_type)

    def _put_file(self, key: str, data: BinaryIO, length: int, content_type: str) -> None:
        self.client.put_object(
            self.bucket,
            key,
            data,
            length=length,
            content_type=content_type,
        )
