"""通用 LLM 全量取证层（r350 自 arcade 收归）：逐笔落盘 prompt/system/响应/账单/错误。

与聚合观测面分工：usage 计量/平台 metrics 只落计数与账单，不落载荷原文；本层是唯一「看调用原文」
的取证面。落盘根、scope 分桶字段名、体积帽、保留期均可配置（configure），零业务语义，跨应用复用。

体积治理：images 永不落盘正文（记 mime/字节/sha1，可按内容寻址落 blobs 指针）；单字段超软帽
溢出到 blobs 留指针；单 scope 单日超体积帽滚动分片（保留 .prev）；错误记录独立 .err.jsonl 不丢；
保留期由 sweep 清扫。写入 fail-open：任何异常只告警，绝不影响 LLM 调用主路径。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import shutil
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

from nexus.logging import get_logger

logger = get_logger("nexus.llm_trace")

RETENTION_DAYS = 7
MAX_FILE_BYTES = 24 * 1024 * 1024
FIELD_CAP_CHARS = 160_000

_root: Path | Callable[[], Path] | None = None
_scope_field = "scope"
_retention_days = RETENTION_DAYS
_max_bytes = MAX_FILE_BYTES
_field_cap = FIELD_CAP_CHARS
_request_id_provider: Callable[[], str] | None = None

_scope: ContextVar[object] = ContextVar("nexus_trace_scope", default=0)
_attempt: ContextVar[int] = ContextVar("nexus_trace_attempt", default=-1)
_stage: ContextVar[str] = ContextVar("nexus_trace_stage", default="")
_overflow: set[str] = set()


def configure(
    root: Path | str | Callable[[], Path] | None = None,
    *,
    scope_field: str | None = None,
    retention_days: int | None = None,
    max_file_bytes: int | None = None,
    field_cap_chars: int | None = None,
    request_id_provider: Callable[[], str] | None = None,
) -> None:
    global _root, _scope_field, _retention_days, _max_bytes, _field_cap, _request_id_provider
    if root is not None:
        _root = root
    if scope_field is not None:
        _scope_field = str(scope_field)
    if retention_days is not None:
        _retention_days = int(retention_days)
    if max_file_bytes is not None:
        _max_bytes = int(max_file_bytes)
    if field_cap_chars is not None:
        _field_cap = int(field_cap_chars)
    if request_id_provider is not None:
        _request_id_provider = request_id_provider


def _current_request_id() -> str:
    provider = _request_id_provider
    try:
        if provider is not None:
            return str(provider() or "")
        from nexus.context import get_request_id

        return str(get_request_id() or "")
    except Exception:
        return ""


def _dir() -> Path:
    root = _root
    if callable(root):
        return Path(root())
    if root is not None:
        return Path(root)
    return Path(os.environ.get("NEXUS_LLM_TRACE_DIR", "data/llm_traces"))


def set_scope(value: object) -> None:
    _scope.set(value if value is not None else 0)


def set_attempt(attempt: int) -> None:
    _attempt.set(int(attempt))


def set_stage(stage: str) -> None:
    _stage.set(str(stage or ""))


@contextlib.contextmanager
def trace_scope(value: object):
    token = _scope.set(value if value is not None else 0)
    try:
        yield
    finally:
        _scope.reset(token)


@contextlib.contextmanager
def trace_stage(stage: str):
    token = _stage.set(str(stage or ""))
    try:
        yield
    finally:
        _stage.reset(token)


def _bucket(scope: object) -> str:
    if isinstance(scope, int):
        return str(scope) if scope else "na"
    text = str(scope or "")
    return text or "na"


def _day_now() -> str:
    return time.strftime("%Y%m%d")


def image_meta(url: str, day: str = "") -> dict[str, object]:
    text = str(url or "")
    if text.startswith("data:"):
        head, _, payload = text.partition(",")
        mime = head[5:].split(";", 1)[0] or "unknown"
        raw = b""
        try:
            raw = base64.b64decode(payload, validate=False)
            size = len(raw)
        except Exception:
            size = len(payload) * 3 // 4
        meta: dict[str, object] = {
            "kind": "data", "mime": mime, "bytes": size,
            "sha1": hashlib.sha1(payload.encode("ascii", "ignore")).hexdigest()[:10]}
        if day and raw and size <= 2 * 1024 * 1024:
            ref = _write_blob(day, raw, mime.split("/")[-1].split("+")[0] or "bin")
            if ref:
                meta["path"] = ref
        return meta
    if text.startswith(("http://", "https://")):
        return {"kind": "url", "url": text[:300]}
    return {"kind": "raw", "len": len(text)}


def _write_blob(day: str, raw: bytes, ext: str) -> str:
    try:
        blob_dir = _dir() / day / "blobs"
        blob_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(raw).hexdigest()[:16]
        path = blob_dir / f"{digest}.{ext}"
        if not path.exists():
            path.write_bytes(raw)
        return f"blobs/{path.name}"
    except OSError:
        return ""


def _field(text: str, day: str) -> str:
    value = str(text or "")
    if len(value) <= _field_cap:
        return value
    ref = _write_blob(day, value.encode("utf-8"), "txt")
    if ref:
        return value[:_field_cap] + f"…〔trace 溢出，原文 {len(value)} 字符见 {ref}〕"
    return value[:_field_cap] + f"…〔trace 软帽截断，原文 {len(value)} 字符〕"


def record(
    caller: str,
    face: str = "",
    task_type: str = "",
    *,
    prompt: str = "",
    system: str = "",
    messages: list[dict[str, str]] | None = None,
    response: str = "",
    data: object = None,
    images: list[str] | None = None,
    usage: dict[str, object] | None = None,
    call: dict[str, object] | None = None,
    error: str = "",
    latency_ms: int | None = None,
    tool_calls: list[dict[str, str]] | None = None,
) -> None:
    day = _day_now()
    scope = _scope.get()
    entry: dict[str, object] = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        _scope_field: scope,
        "attempt": _attempt.get(),
        "stage": _stage.get(),
        "caller": caller,
        "face": face,
        "task_type": task_type,
    }
    rid = _current_request_id()
    if rid:
        entry["request_id"] = rid
    if prompt:
        entry["prompt"] = _field(prompt, day)
    if system:
        entry["system"] = _field(system, day)
    if messages:
        entry["messages"] = [
            {"role": m.get("role"), "content": _field(str(m.get("content") or ""), day)}
            for m in messages
        ]
    if response:
        entry["response"] = _field(response, day)
    if tool_calls:
        entry["tool_calls"] = [
            {"name": str(tc.get("name") or ""), "arguments": _field(str(tc.get("arguments") or ""), day)}
            for tc in tool_calls
        ]
    if data is not None:
        try:
            entry["data"] = _field(json.dumps(data, ensure_ascii=False, default=str), day)
        except Exception:
            entry["data"] = f"<unserializable {type(data).__name__}>"
    if images:
        entry["images"] = [image_meta(u, day) for u in images]
    if usage:
        entry["usage"] = usage
    if call:
        entry["call"] = call
    if error:
        entry["error"] = str(error)[:300]
    if latency_ms is not None:
        entry["latency_ms"] = latency_ms
    try:
        _append(entry, _bucket(scope))
    except Exception as exc:
        logger.warning("llm_trace append failed: %s", str(exc)[:120])


def _append(entry: dict[str, object], bucket: str) -> None:
    day = str(entry["ts"])[:10].replace("-", "")
    directory = _dir() / day
    directory.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False, default=str) + "\n"
    if entry.get("error"):
        with (directory / f"{bucket}.err.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line)
        return
    path = directory / f"{bucket}.jsonl"
    try:
        if path.exists() and path.stat().st_size + len(line.encode("utf-8")) > _max_bytes:
            _rotate(path)
    except OSError:
        pass
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)


def _rotate(path: Path) -> None:
    target = path.parent / f"{path.stem}.prev"
    try:
        path.replace(target)
    except OSError:
        pass
    key = str(path)
    if key not in _overflow:
        _overflow.add(key)
        logger.warning("llm_trace shard rotated: %s", key)


def _trace_files(scope: object) -> list[Path]:
    root = _dir()
    bucket = _bucket(scope)
    if not root.exists():
        return []
    files: list[Path] = []
    for day in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        if not day.is_dir() or not day.name.isdigit():
            continue
        for name in (f"{bucket}.jsonl", f"{bucket}.prev", f"{bucket}.err.jsonl"):
            path = day / name
            if path.exists():
                files.append(path)
    return files


def tail_lines(scope: object, limit: int = 200) -> list[str]:
    rows: list[str] = []
    for path in _trace_files(scope):
        try:
            rows.extend(path.read_text(encoding="utf-8").splitlines())
        except OSError:
            continue
    rows = [row for row in rows if row.strip()]
    return rows[-max(1, int(limit)):]


def read_traces(scope: object, limit: int = 50, errors_only: bool = False) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for line in tail_lines(scope, limit * 4):
        try:
            item = json.loads(line)
        except Exception:
            continue
        if not isinstance(item, dict):
            continue
        if errors_only and not item.get("error"):
            continue
        rows.append(item)
    return rows[-max(1, int(limit)):]


def sweep(retention_days: int | None = None) -> int:
    days = _retention_days if retention_days is None else int(retention_days)
    root = _dir()
    if not root.exists():
        return 0
    cutoff = time.strftime("%Y%m%d", time.localtime(time.time() - days * 86400))
    removed = 0
    for child in root.iterdir():
        if not child.is_dir() or not child.name.isdigit() or len(child.name) != 8:
            continue
        if child.name >= cutoff:
            continue
        shutil.rmtree(child, ignore_errors=True)
        removed += 1
    return removed


async def sweep_async(retention_days: int | None = None) -> int:
    return await asyncio.to_thread(sweep, retention_days)


__all__ = [
    "RETENTION_DAYS", "MAX_FILE_BYTES", "FIELD_CAP_CHARS", "configure",
    "image_meta", "read_traces", "record", "set_attempt", "set_scope", "set_stage",
    "sweep", "sweep_async", "tail_lines", "trace_scope", "trace_stage",
]
