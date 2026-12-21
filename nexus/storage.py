"""通用持久化原语（r348 收归自 arcade atomic_io/jsonl_store）：原子写 + JSONL 账本。

跨仓横切、零业务语义：进程被杀不留半截文件；JSONL 尾部读容忍坏行。
消费面：任意需要「整库原子回写/逐行账本」的后端应用，直接 import 本模块，禁再手搓 tmp+os.replace。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    _atomic_write(path, text.encode("utf-8"))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    _atomic_write(path, bytes(data))


def read_jsonl(path: Path, tail: int | None = None) -> list[dict[str, object]]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    if tail is not None and tail > 0:
        lines = lines[-tail:]
    rows: list[dict[str, object]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    atomic_write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n")


__all__ = ["atomic_write_text", "atomic_write_bytes", "read_jsonl", "write_jsonl"]
