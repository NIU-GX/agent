"""文档上传与入库任务查询：MinIO 存原文，Postgres 存状态，RabbitMQ 驱动流水线。"""

from __future__ import annotations

from pathlib import PurePath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from rag.models import (
    ChunkOptions,
    ChunkStrategy,
    EmbeddingOptions,
    IngestOptions,
    ParseMode,
    ParseOptions,
)
from voice.media import MEDIA_SUFFIXES, probe_duration

from shared.config import settings
from shared.rag_store import Principal
from shared.schemas import DocumentStatus, ReindexRequest

from app.core.security import require_principal
from app.core.media_response import media_response

router = APIRouter()


_ALLOWED_SUFFIXES = {
    ".md",
    ".txt",
    ".json",
    ".csv",
    ".log",
    ".html",
    ".htm",
    ".pdf",
    ".docx",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".webm",
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
    ".mp4",
    ".mov",
}


async def _validate_upload(file: UploadFile) -> tuple[str, int]:
    filename = PurePath(file.filename or "upload.bin").name
    suffix = PurePath(filename).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise HTTPException(status_code=415, detail="unsupported file type")
    total, head = 0, b""
    max_bytes = (
        settings.voice_kb_max_upload_bytes
        if suffix in MEDIA_SUFFIXES
        else settings.rag_max_upload_bytes
    )
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if len(head) < 4096:
            head += chunk[: 4096 - len(head)]
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="file exceeds upload limit")
    if total == 0:
        raise HTTPException(status_code=400, detail="empty file")
    if suffix == ".pdf" and not head.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="invalid pdf signature")
    if suffix == ".docx" and not head.startswith(b"PK"):
        raise HTTPException(status_code=415, detail="invalid docx signature")
    await file.seek(0)
    if suffix in MEDIA_SUFFIXES:
        raw = await file.read()
        try:
            duration = await probe_duration(raw, filename)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=415, detail="invalid media") from exc
        if duration > settings.voice_kb_max_duration_seconds:
            raise HTTPException(status_code=413, detail="media exceeds duration limit")
        await file.seek(0)
    return filename, total


async def _upload_document(
    *, request: Request, file: UploadFile, principal: Principal, kb_id: str, options: IngestOptions
):
    container = request.app.state.container
    try:
        await container.rag_store.ensure_kb_access(principal, kb_id, write=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    filename, size = await _validate_upload(file)
    # 使用临时 UUID 前缀；创建 version 后不会覆盖任何已有原文。
    import uuid

    staging_id = str(uuid.uuid4())
    key = f"raw/{principal.tenant_id}/{kb_id}/{staging_id}/{filename}"
    put_file = getattr(container.object_store, "put_file", None)
    if put_file:
        await put_file(key, file.file, size, file.content_type or "application/octet-stream")
    else:
        await container.object_store.put_bytes(
            key, await file.read(), file.content_type or "application/octet-stream"
        )
    record = await container.rag_store.create_document_with_outbox(
        tenant_id=principal.tenant_id,
        kb_id=kb_id,
        filename=filename,
        blob_key=key,
        source_size_bytes=size,
        options=options.model_dump(mode="json"),
    )
    return {**record, "status": DocumentStatus.UPLOADED.value}


@router.post("/knowledge-bases/{kb_id}/documents")
async def upload_document(
    request: Request,
    kb_id: str,
    file: UploadFile = File(...),
    parse_mode: ParseMode = Form(default=ParseMode.TEXT),
    parse_language: str = Form(default="ch"),
    chunk_strategy: ChunkStrategy = Form(default=ChunkStrategy.MOLECULE),
    child_chunk_size: int = Form(default=800, ge=128, le=20_000),
    parent_chunk_size: int = Form(default=2400, ge=256, le=60_000),
    overlap_before: int = Form(default=120, ge=0, le=4000),
    overlap_after: int = Form(default=120, ge=0, le=4000),
    embedding_model: str | None = Form(default=None),
    principal: Principal = Depends(require_principal),
):
    filename_hint = PurePath(file.filename or "").suffix.lower()
    if filename_hint in MEDIA_SUFFIXES and parse_mode == ParseMode.TEXT:
        parse_mode = ParseMode.MEDIA
    options = IngestOptions(
        parse=ParseOptions(mode=parse_mode, language=parse_language),
        chunk=ChunkOptions(
            strategy=chunk_strategy,
            child_size=child_chunk_size,
            parent_size=parent_chunk_size,
            overlap_before=overlap_before,
            overlap_after=overlap_after,
        ),
        embedding=EmbeddingOptions(model=embedding_model),
    )
    return await _upload_document(
        request=request, file=file, principal=principal, kb_id=kb_id, options=options
    )


@router.post("/documents", deprecated=True)
async def upload_legacy_document(
    request: Request,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_principal),
):
    """迁移期兼容入口，写入 legacy KB；新客户端必须使用 KB 路径。"""
    if principal.tenant_id != settings.legacy_tenant_id:
        raise HTTPException(status_code=410, detail="use /knowledge-bases/{kb_id}/documents")
    return await _upload_document(
        request=request,
        file=file,
        principal=principal,
        kb_id=settings.legacy_knowledge_base_id,
        options=IngestOptions(),
    )


@router.post("/documents/{version_id}/publish")
async def publish_media_document(
    version_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    try:
        await request.app.state.container.rag_store.publish_media_version(principal, version_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"version_id": version_id, "status": "ready"}


@router.get("/documents/{version_id}/media")
async def document_media(
    version_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    item = await request.app.state.container.rag_store.media_object_for_version(
        principal, version_id
    )
    if item is None:
        raise HTTPException(status_code=404, detail="media document not found")
    suffix = PurePath(item["filename"]).suffix.lower()
    if suffix not in MEDIA_SUFFIXES:
        raise HTTPException(status_code=415, detail="document is not media")
    raw = await request.app.state.container.object_store.get_bytes(item["object_key"])
    types = {
        ".webm": "audio/webm",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
    }
    return media_response(request, raw, types.get(suffix, "application/octet-stream"))


@router.get("/documents")
async def list_documents(
    request: Request,
    kb_id: str | None = None,
    principal: Principal = Depends(require_principal),
):
    """跨可见库的文档列表；可传 kb_id 过滤（无权限返回 403）。"""
    visible = {
        item["id"]
        for item in await request.app.state.container.rag_store.list_knowledge_bases(principal)
    }
    if kb_id:
        if kb_id not in visible:
            raise HTTPException(status_code=403, detail="knowledge base access denied")
        scope = {kb_id}
    else:
        scope = visible
    items = await request.app.state.container.rag_store.list_documents_for_scope(principal, scope)
    return {"items": items}


@router.delete("/documents/{version_id}")
async def delete_document(
    version_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    """软删除文档版本（tombstone）：列表与检索立即不可见。"""
    try:
        deleted = await request.app.state.container.rag_store.delete_document_version(
            principal, version_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="document version not found")
    return {"deleted": True, "version_id": version_id}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request, principal: Principal = Depends(require_principal)):
    job = await request.app.state.container.rag_store.get_stage_run(principal, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.get("/documents/versions/{version_id}/lineage")
async def get_document_lineage(
    version_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    """按文档版本返回入库血缘：各阶段产物指针、统计与耗时。"""
    items = await request.app.state.container.rag_store.get_version_lineage(principal, version_id)
    if not items:
        raise HTTPException(status_code=404, detail="document version not found")
    return {"version_id": version_id, "stages": items}


@router.post("/knowledge-bases/{kb_id}/reindex")
async def start_reindex(
    kb_id: str,
    body: ReindexRequest,
    request: Request,
    principal: Principal = Depends(require_principal),
):
    """发起 embedding 模型迁移：克隆活跃文档版本，从 parse 全量重跑。"""
    try:
        return await request.app.state.container.rag_store.start_embedding_migration(
            principal,
            kb_id,
            target_model=body.model,
            target_version=body.version,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/knowledge-bases/{kb_id}/reindex")
async def reindex_status(
    kb_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    try:
        return await request.app.state.container.rag_store.embedding_migration_status(
            principal, kb_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/knowledge-bases/{kb_id}/reindex/activate")
async def activate_reindex(
    kb_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    """全部克隆就绪后原子切换生效的 embedding 版本。"""
    try:
        return await request.app.state.container.rag_store.activate_embedding_version(
            principal, kb_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/replay", status_code=202)
async def replay_job(
    job_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    try:
        await request.app.state.container.rag_store.replay_failed_stage(principal, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"job_id": job_id, "status": "queued"}
