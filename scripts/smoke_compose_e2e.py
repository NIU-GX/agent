"""Compose 端到端冒烟：上传→检索→SSE diagnostics→metrics。

补跑 tasks.md 8.2 的遗留验证项；只依赖标准库。
用法：
    python scripts/smoke_compose_e2e.py --base-url http://localhost:8000
退出码 0=全链路通过，1=任一断言失败。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API_KEY = "dev-api-key-change-me"
STAGES = ("parse", "chunk", "embed", "index")
DOC_TEMPLATE = """# Smoke Test Document

## Overview

This document exists to verify the RAG pipeline end to end.
Marker code: {marker}.

## Deployment Policy

The release freeze window for the smoke project is every Friday 18:00 to Sunday 06:00 UTC.
During the freeze window only hotfix deployments are allowed, and each hotfix requires
explicit approval from the on-call engineer.

## Rollback Procedure

Rollback must finish within 15 minutes. The rollback owner posts the rollback record
to the operations channel with marker {marker}.
"""


def request_json(method: str, url: str, *, body=None, headers=None, timeout=30):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode())


def upload_document(base: str, kb_id: str, filename: str, content: bytes):
    boundary = uuid.uuid4().hex
    parts = [
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="parse_mode"\r\n\r\ntext\r\n'
        ),
    ]
    file_part = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{filename}"\r\nContent-Type: text/markdown\r\n\r\n'
    ).encode() + content + b"\r\n"
    body = "".join(parts).encode() + file_part + f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{base}/knowledge-bases/{kb_id}/documents",
        data=body,
        method="POST",
        headers={
            "X-API-Key": API_KEY,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def sse_events(base: str, body: dict):
    """流式读取 SSE，返回 [(event, data_dict), ...]。"""
    req = urllib.request.Request(
        f"{base}/chat/stream",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"X-API-Key": API_KEY, "Content-Type": "application/json"},
    )
    events: list[tuple[str, dict]] = []
    event_name = ""
    with urllib.request.urlopen(req, timeout=180) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:") and event_name:
                events.append((event_name, json.loads(line[len("data:") :].strip())))
                event_name = ""
    return events


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000/api/v1")
    ap.add_argument("--ingest-timeout", type=int, default=240)
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> bool:
        checks.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        return ok

    # 0. health
    deadline = time.time() + 90
    while True:
        try:
            status, _ = request_json("GET", f"{base}/health",
                                     headers={"X-API-Key": API_KEY}, timeout=5)
            if status == 200:
                break
        except Exception:
            pass
        if time.time() > deadline:
            check("api health", False, "API 未在 90s 内就绪")
            return summarize(checks)
        time.sleep(2)
    check("api health", True)

    # 1. 创建 KB 并上传文档
    kb_name = f"smoke-e2e-{uuid.uuid4().hex[:8]}"
    _, kb = request_json("POST", f"{base}/knowledge-bases", body={"name": kb_name},
                         headers={"X-API-Key": API_KEY})
    kb_id = kb["id"]
    marker = uuid.uuid4().hex[:12]
    doc = upload_document(
        base, kb_id, f"smoke-{marker}.md", DOC_TEMPLATE.format(marker=marker).encode()
    )
    version_id, job_id = doc["version_id"], doc["job_id"]
    print(f"    kb={kb_id} version={version_id} job={job_id}")

    # 2. 轮询血缘直到四阶段全部 succeeded（或任一 failed）
    lineage: list[dict] = []
    by_stage: dict[str, dict] = {}
    deadline = time.time() + args.ingest_timeout
    while time.time() < deadline:
        try:
            _, payload = request_json(
                "GET", f"{base}/documents/versions/{version_id}/lineage",
                headers={"X-API-Key": API_KEY},
            )
            lineage = payload.get("stages") or []
        except Exception:  # noqa: BLE001 — 瞬时错误按未就绪处理
            time.sleep(3)
            continue
        by_stage = {row["stage"]: row for row in lineage}
        by_stage = {row["stage"]: row for row in lineage}
        if any(by_stage.get(s, {}).get("status") == "failed" for s in STAGES):
            break
        if all(by_stage.get(s, {}).get("status") == "succeeded" for s in STAGES):
            break
        time.sleep(3)
    stages_ok = all(
        by_stage.get(s, {}).get("status") == "succeeded"
        for s in STAGES
    ) and len(lineage) >= 4
    detail = " | ".join(
        f"{row['stage']}:{row['status']}({row.get('duration_ms') or 0}ms)" for row in lineage
    )
    if not check("ingest 四阶段血缘全部成功", stages_ok, detail):
        return summarize(checks)
    check("lineage 含 stats/duration 字段",
          all("duration_ms" in row for row in lineage))

    # 3. 检索对话：SSE v2 事件流，rag.diagnostics 必须在 run_finished 前下发
    events = sse_events(base, {
        "message": "During which window are deployments frozen, and what is required for a hotfix?",
        "enable_rag": True,
        "knowledge_base_ids": [kb_id],
        "strategy": "react",
    })
    names = [name for name, _ in events]
    diag_idx = next((i for i, (name, _) in enumerate(events) if name == "rag.diagnostics"), -1)
    finished_idx = next((i for i, (name, _) in enumerate(events) if name == "run_finished"), -1)
    finished = [data for name, data in events if name == "run_finished"]
    started = [data for name, data in events if name == "run_started"]
    check("SSE 含 run_started 首事件（v2）",
          bool(started) and names[0] == "run_started", f"events={names[:6]}")
    check("SSE 含 run_finished 终态事件（v2）", bool(finished), f"events={names[-6:]}")
    check("SSE 下发 rag.diagnostics 事件（run_finished 之前）",
          diag_idx != -1 and 0 <= diag_idx < finished_idx,
          f"diagnostics@{diag_idx} run_finished@{finished_idx}")
    diag = events[diag_idx][1] if diag_idx != -1 else None
    if diag:
        inner = diag.get("data") or {}
        stages = inner.get("stages") or []
        legs = inner.get("legs") or {}
        stage_names = [s.get("stage") for s in stages]
        check("diagnostics 含检索 legs", bool(legs), ",".join(sorted(legs)) or str(list(inner)))
        check("diagnostics 含各阶段计时", len(stages) >= 3 and all(s.get("ms") is not None for s in stages),
              "stages=" + ",".join(n for n in stage_names if n))
        check("diagnostics 含 fusion_mode",
              isinstance(inner.get("fusion_mode"), str) and bool(inner["fusion_mode"]),
              str(inner.get("fusion_mode")))
    if finished:
        usage = finished[-1].get("usage") or {}
        check("run_finished 载荷含 usage 终值",
              all(k in usage for k in ("prompt_tokens", "completion_tokens", "steps", "compactions")),
              json.dumps(usage, ensure_ascii=False))
    answer_text = json.dumps(finished[-1], ensure_ascii=False) if finished else ""
    deltas = "".join(str(data.get("text") or "") for name, data in events if name == "message_delta")
    check("message_delta 流式内容与终答一致或非空",
          (not finished) or (not deltas) or (str(finished[-1].get("answer") or "")[:40] in deltas + answer_text),
          f"deltas={len(deltas)} chars")
    check("回答引用到文档内容（freeze/hotfix）",
          ("freeze" in answer_text.lower()) or ("hotfix" in answer_text.lower()) or
          ("freeze" in deltas.lower()) or ("hotfix" in deltas.lower()),
          answer_text[:200])

    # 4. badcase 不应触发（top_score 高于阈值时归集跳过）；此处仅验证接口不报错
    try:
        status, metrics = request_json("GET", f"{base}/metrics/rag",
                                       headers={"X-API-Key": API_KEY})
        blob = json.dumps(metrics)
        check("GET /metrics/rag 返回阶段聚合",
              status == 200 and ("embed" in blob or "parse" in blob), blob[:300])
    except Exception as exc:  # noqa: BLE001
        check("GET /metrics/rag 返回阶段聚合", False, repr(exc))
    try:
        req = urllib.request.Request(f"{base}/metrics/rag/prometheus",
                                     headers={"X-API-Key": API_KEY})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode()
        lines = [ln for ln in text.splitlines() if ln.startswith("agent_rag_")]
        numeric = [ln for ln in lines if ln.rsplit(" ", 1)[-1].replace(".", "").isdigit()]
        check("prometheus 文本端点可解析", bool(numeric), f"{len(lines)} 行指标")
    except Exception as exc:  # noqa: BLE001
        check("prometheus 文本端点可解析", False, repr(exc))

    return summarize(checks)


def summarize(checks) -> int:
    failed = [c for c in checks if not c[1]]
    print("\n===== 冒烟结果 =====")
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
    print(f"共 {len(checks)} 项，失败 {len(failed)} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
