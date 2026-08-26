"""评测数据集实体：版本化导入 / 回流并入 / 锚点解析状态管理。

数据集从仓库 JSONL 升级为一等实体：cases 行带整数 version（轻量版本化，
按 version 过滤即可重现任一版本），锚点解析以"检索探针 + 唯一命中才回填"
的方式把 heading 锚点映射为真实 doc_id。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base, Database, _utcnow
from shared.eval_case_store import question_hash


class EvalDatasetRow(Base):
    __tablename__ = "eval_datasets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    latest_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class EvalDatasetCaseRow(Base):
    __tablename__ = "eval_dataset_cases"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    golden_doc_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    golden_chunks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    query_variants_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    provenance_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    #: 行内其余字段的完整保留（strategy / expected_tools / success_contains 等），
    #: 使轨迹/安全类数据集经实体评测时与 JSONL 行为一致。
    extra_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    external_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


_CANONICAL_CASE_FIELDS = frozenset(
    {
        "question",
        "golden_doc_ids",
        "golden_chunks",
        "query_variants",
        "provenance",
        "external_key",
    }
)


def _dataset_to_dict(
    row: EvalDatasetRow,
    *,
    case_count: int = 0,
    resolved_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "tags": json.loads(row.tags_json or "[]"),
        "latest_version": row.latest_version,
        "case_count": case_count,
        "resolved_count": resolved_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _case_to_dict(row: EvalDatasetCaseRow) -> dict[str, Any]:
    """案例行 → 与 JSONL schema 兼容的评测行（可直接喂 runner）。"""
    return {
        "id": row.id,
        "version": row.version,
        "question": row.question,
        "golden_doc_ids": json.loads(row.golden_doc_ids_json or "[]"),
        "golden_chunks": json.loads(row.golden_chunks_json or "[]"),
        "query_variants": json.loads(row.query_variants_json or "[]"),
        "provenance": json.loads(row.provenance_json or "{}"),
        "extra": json.loads(row.extra_json or "{}"),
        "resolved": bool(row.resolved),
        "enabled": bool(row.enabled),
    }


class EvalDatasetStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_or_get(
        self,
        *,
        name: str,
        description: str = "",
        tags: list[str] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """返回 (实体, 是否新建)；同名幂等。"""
        async with self.db.session() as session:
            existing = (
                await session.execute(select(EvalDatasetRow).where(EvalDatasetRow.name == name))
            ).scalar_one_or_none()
            if existing is not None:
                return _dataset_to_dict(existing), False
            row = EvalDatasetRow(
                id=str(uuid4()),
                name=name,
                description=description,
                tags_json=json.dumps(tags or [], ensure_ascii=False),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                # 多 API worker 首次并发种子时允许其中一个赢得唯一键。
                await session.rollback()
                existing = (
                    await session.execute(select(EvalDatasetRow).where(EvalDatasetRow.name == name))
                ).scalar_one()
                return _dataset_to_dict(existing), False
            return _dataset_to_dict(row), True

    async def get(self, dataset_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(EvalDatasetRow, dataset_id)
            if row is None:
                return None
            case_count, resolved = await self._counts(session, dataset_id)
            return _dataset_to_dict(row, case_count=case_count, resolved_count=resolved)

    async def list_datasets(self) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(EvalDatasetRow).order_by(EvalDatasetRow.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            out: list[dict[str, Any]] = []
            for row in rows:
                case_count, resolved = await self._counts(session, row.id)
                out.append(_dataset_to_dict(row, case_count=case_count, resolved_count=resolved))
            return out

    @staticmethod
    async def _counts(session: Any, dataset_id: str) -> tuple[int, int]:
        from sqlalchemy import func

        total = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(EvalDatasetCaseRow)
                    .where(EvalDatasetCaseRow.dataset_id == dataset_id)
                )
            ).scalar_one()
        )
        resolved = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(EvalDatasetCaseRow)
                    .where(
                        EvalDatasetCaseRow.dataset_id == dataset_id,
                        EvalDatasetCaseRow.resolved.is_(True),
                    )
                )
            ).scalar_one()
        )
        return total, resolved

    async def add_cases(
        self,
        *,
        dataset_id: str,
        cases: list[dict[str, Any]],
        bump_version: bool = False,
        dedup_by_hash: bool = False,
    ) -> int:
        """批量追加案例。

        cases 行字段兼容 JSONL schema：question / golden_doc_ids /
        golden_chunks / query_variants / provenance；可选 external_key 去重。
        返回实际新增条数。
        """
        async with self.db.session() as session:
            ds = await session.get(EvalDatasetRow, dataset_id)
            if ds is None:
                raise ValueError(f"dataset not found: {dataset_id}")
            version = ds.latest_version + 1 if bump_version else ds.latest_version
            added = 0
            existing_hashes: set[str] = set()
            existing_keys: set[str] = set()
            if dedup_by_hash:
                rows = (
                    (
                        await session.execute(
                            select(EvalDatasetCaseRow.question_hash).where(
                                EvalDatasetCaseRow.dataset_id == dataset_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                existing_hashes = set(rows)
            keys_rows = (
                (
                    await session.execute(
                        select(EvalDatasetCaseRow.external_key).where(
                            EvalDatasetCaseRow.dataset_id == dataset_id,
                            EvalDatasetCaseRow.external_key.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_keys = {k for k in keys_rows if k}

            for case in cases:
                question = str(case.get("question") or "").strip()
                if not question:
                    continue
                digest = question_hash(question)
                if dedup_by_hash and digest in existing_hashes:
                    continue
                ext_key = str(case.get("external_key") or "") or None
                if ext_key and ext_key in existing_keys:
                    continue
                extra = {
                    key: value
                    for key, value in case.items()
                    if key not in _CANONICAL_CASE_FIELDS
                }
                session.add(
                    EvalDatasetCaseRow(
                        id=str(uuid4()),
                        dataset_id=dataset_id,
                        version=version,
                        question=question,
                        question_hash=digest,
                        golden_doc_ids_json=json.dumps(
                            [str(d) for d in (case.get("golden_doc_ids") or [])],
                            ensure_ascii=False,
                        ),
                        golden_chunks_json=json.dumps(
                            [str(c) for c in (case.get("golden_chunks") or [])],
                            ensure_ascii=False,
                        ),
                        query_variants_json=json.dumps(
                            [str(v) for v in (case.get("query_variants") or [])],
                            ensure_ascii=False,
                        ),
                        provenance_json=json.dumps(
                            case.get("provenance") or {}, ensure_ascii=False, default=str
                        ),
                        extra_json=json.dumps(extra, ensure_ascii=False, default=str),
                        external_key=ext_key,
                        # 显式给出 golden_doc_ids 的内置案例已经有文档基准，
                        # 不需要再走“锚点解析”流程。
                        resolved=bool(case.get("golden_doc_ids")),
                    )
                )
                added += 1
                if dedup_by_hash:
                    existing_hashes.add(digest)
                if ext_key:
                    existing_keys.add(ext_key)

            if added and version != ds.latest_version:
                ds.latest_version = version
            ds.updated_at = _utcnow()
            await session.commit()
            return added

    async def backfill_cases(self, dataset_id: str, cases: list[dict[str, Any]]) -> int:
        """补齐已有实体中缺失的 JSONL 字段，不覆盖用户已编辑的内容。"""
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(EvalDatasetCaseRow).where(
                            EvalDatasetCaseRow.dataset_id == dataset_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_hash = {row.question_hash: row for row in rows}
            updated = 0
            for case in cases:
                question = str(case.get("question") or "").strip()
                row = by_hash.get(question_hash(question)) if question else None
                if row is None:
                    continue
                extra = {
                    key: value
                    for key, value in case.items()
                    if key not in _CANONICAL_CASE_FIELDS
                }
                changed = False
                if extra and row.extra_json in {"", "{}", None}:
                    row.extra_json = json.dumps(extra, ensure_ascii=False, default=str)
                    changed = True
                if case.get("golden_doc_ids") and row.golden_doc_ids_json in {"", "[]", None}:
                    row.golden_doc_ids_json = json.dumps(
                        [str(d) for d in case["golden_doc_ids"]], ensure_ascii=False
                    )
                    row.resolved = True
                    changed = True
                if changed:
                    updated += 1
            if updated:
                await session.commit()
            return updated

    async def list_cases(
        self,
        dataset_id: str,
        *,
        version: int | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(EvalDatasetCaseRow).where(
                EvalDatasetCaseRow.dataset_id == dataset_id
            )
            if version is not None:
                stmt = stmt.where(EvalDatasetCaseRow.version == version)
            stmt = stmt.order_by(EvalDatasetCaseRow.created_at.asc()).limit(min(max(limit, 1), 5000))
            rows = (await session.execute(stmt)).scalars().all()
            return [_case_to_dict(r) for r in rows]

    async def eval_rows(self, dataset_id: str) -> list[dict[str, Any]]:
        """启用的全部案例 → runner 兼容评测行（剥离实体字段）。"""
        out: list[dict[str, Any]] = []
        for case in await self.list_cases(dataset_id):
            if not case["enabled"]:
                continue
            row = {
                "question": case["question"],
                "golden_doc_ids": case["golden_doc_ids"],
                "golden_chunks": case["golden_chunks"],
                "query_variants": case["query_variants"],
                "provenance": case["provenance"],
            }
            # 轨迹/安全数据集的 schema 位于 extra_json 中，恢复为 runner 需要的平铺行。
            extra = case.get("extra")
            if isinstance(extra, dict):
                row.update(extra)
            out.append(row)
        return out

    async def list_pending_anchor_cases(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """待解析案例：有锚点、未解析、无真实 doc_id。"""
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(EvalDatasetCaseRow)
                        .where(
                            EvalDatasetCaseRow.resolved.is_(False),
                            EvalDatasetCaseRow.enabled.is_(True),
                        )
                        .order_by(EvalDatasetCaseRow.created_at.asc())
                        .limit(min(max(limit, 1), 500))
                    )
                )
                .scalars()
                .all()
            )
            # 有 golden_chunks 且 golden_doc_ids 为空的才算
            out = []
            for r in rows:
                chunks = json.loads(r.golden_chunks_json or "[]")
                docs = json.loads(r.golden_doc_ids_json or "[]")
                if chunks and not docs:
                    out.append(_case_to_dict(r))
            return out[:limit]

    async def update_resolved(self, case_id: str, *, doc_ids: list[str]) -> dict[str, Any] | None:
        """回填解析结果并标记已解析。"""
        async with self.db.session() as session:
            row = await session.get(EvalDatasetCaseRow, case_id)
            if row is None:
                return None
            row.golden_doc_ids_json = json.dumps(doc_ids, ensure_ascii=False)
            row.resolved = True
            await session.commit()
            return _case_to_dict(row)
