"""工作区文件原语：行号分页读、原子写、唯一片段补丁、grep/glob/目录清单（可注入校验钩子）。"""
from __future__ import annotations

import fnmatch
import re
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path


class WorkspaceError(Exception):
    """工作区文件操作的可回喂错误：路径越界/文件缺失/补丁不命中/超限。"""


@dataclass(frozen=True)
class WorkspaceCaps:
    read_lines: int = 200
    read_max_lines: int = 2000
    read_max_bytes: int = 50000
    write_max_bytes: int = 200000
    grep_max_matches: int = 200
    list_max_entries: int = 800
    scan_max_file_bytes: int = 2000000


Validator = Callable[[str, str], tuple[bool, str]]


def render_lines(rel: str, text: str, offset: int, limit: int, max_lines: int, max_bytes: int) -> str:
    lines = text.splitlines()
    total = len(lines)
    start = max(0, int(offset))
    if total == 0:
        return f"[{rel} 共 0 行；空文件]\n"
    if start >= total:
        return f"[{rel} 共 {total} 行；offset={start} 超出末尾，回读用 offset=0]\n"
    want = max(1, min(int(limit), max_lines))
    end = min(total, start + want)
    rendered: list[str] = []
    used = 0
    for idx in range(start, end):
        row = f"{idx + 1}->{lines[idx]}"
        cost = len(row.encode("utf-8")) + 1
        if rendered and used + cost > max_bytes:
            break
        rendered.append(row)
        used += cost
    shown_to = start + len(rendered)
    head = f"[{rel} 共 {total} 行；显示第 {start + 1}-{shown_to} 行"
    if shown_to < total:
        head += f"；续读 offset={shown_to}"
    return f"{head}]\n" + "\n".join(rendered)


class WorkspaceFS:
    def __init__(
        self,
        root: str | Path,
        *,
        validator: Validator | None = None,
        ext_allow: frozenset[str] | None = None,
        caps: WorkspaceCaps | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._validator = validator
        self._ext_allow = ext_allow
        self._caps = caps or WorkspaceCaps()

    @property
    def caps(self) -> WorkspaceCaps:
        return self._caps

    def _resolve(self, rel: str) -> Path:
        clean = str(rel or "").strip().lstrip("/")
        if not clean:
            raise WorkspaceError("路径为空")
        target = (self.root / clean).resolve()
        if target != self.root and self.root not in target.parents:
            raise WorkspaceError(f"路径越界：{rel}")
        return target

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _allowed(self, rel: str) -> bool:
        if self._ext_allow is None:
            return True
        return Path(rel).suffix.lower() in self._ext_allow

    def _iter_text_files(self) -> Iterator[Path]:
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel = self._relative(path)
            if any(part.startswith(".") for part in Path(rel).parts):
                continue
            if not self._allowed(rel):
                continue
            yield path

    def read(self, rel: str, offset: int = 0, limit: int = 0) -> str:
        path = self._resolve(rel)
        if not path.is_file():
            raise WorkspaceError(f"文件不存在：{rel}；先 list_files 或 glob 确认路径")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise WorkspaceError(f"读取失败：{rel}（{type(exc).__name__}）") from exc
        caps = self._caps
        span = int(limit) if int(limit) > 0 else caps.read_lines
        return render_lines(self._relative(path), text, offset, span, caps.read_max_lines, caps.read_max_bytes)

    def write(self, rel: str, content: str) -> str:
        path = self._resolve(rel)
        if not self._allowed(rel):
            raise WorkspaceError(f"不允许的文件类型：{rel}")
        body = str(content or "")
        if not body.strip():
            raise WorkspaceError("正文为空")
        if len(body.encode("utf-8")) > self._caps.write_max_bytes:
            raise WorkspaceError(f"正文超单文件上限 {self._caps.write_max_bytes} 字节，请拆分")
        if self._validator is not None:
            ok, reason = self._validator(self._relative(path), body)
            if not ok:
                raise WorkspaceError(reason or "内容未通过校验")
        self._atomic_write(path, body)
        return f"已写入 {self._relative(path)}（{len(body)} 字符）"

    def apply_patch(self, rel: str, old: str, new: str) -> str:
        path = self._resolve(rel)
        if not path.is_file():
            raise WorkspaceError(f"文件不存在：{rel}")
        body = path.read_text(encoding="utf-8", errors="replace")
        needle = str(old or "")
        if not needle:
            raise WorkspaceError("old 片段为空")
        count = body.count(needle)
        if count == 0:
            raise WorkspaceError("旧片段未命中：先用 read_file/grep 确认原文")
        if count > 1:
            raise WorkspaceError(f"旧片段命中 {count} 次：请带上更多上下文使其唯一")
        candidate = body.replace(needle, str(new or ""), 1)
        if candidate == body or str(new or "").strip() == needle.strip():
            raise WorkspaceError("补丁未产生有效改动：先用 read_file/grep 定位真实待改片段")
        if len(candidate.encode("utf-8")) > self._caps.write_max_bytes:
            raise WorkspaceError(f"补丁后超单文件上限 {self._caps.write_max_bytes} 字节")
        if self._validator is not None:
            ok, reason = self._validator(self._relative(path), candidate)
            if not ok:
                raise WorkspaceError(reason or "内容未通过校验")
        self._atomic_write(path, candidate)
        return f"已更新 {self._relative(path)}"

    def grep(self, pattern: str, glob: str = "") -> str:
        expr = str(pattern or "")
        if not expr:
            raise WorkspaceError("pattern 为空")
        try:
            regex = re.compile(expr)
        except re.error as exc:
            raise WorkspaceError(f"正则非法：{exc}") from exc
        cap = self._caps.grep_max_matches
        matches: list[str] = []
        truncated = False
        unreadable = 0
        for path in self._iter_text_files():
            rel = self._relative(path)
            if glob and not fnmatch.fnmatch(rel, glob):
                continue
            try:
                if path.stat().st_size > self._caps.scan_max_file_bytes:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                unreadable += 1
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    matches.append(f"{rel}:{idx}:{line[:200]}")
                    if len(matches) >= cap:
                        truncated = True
                        break
            if truncated:
                break
        incomplete = "（部分文件不可读，搜索不完整）" if unreadable else ""
        if not matches:
            return "（无匹配" + ("；部分文件不可读，搜索不完整" if unreadable else "") + "）"
        head = f"[grep 命中 {len(matches)}" + ("+ 已截断" if truncated else "") + "]"
        tail = ("\n" + incomplete) if incomplete else ""
        return head + "\n" + "\n".join(matches) + tail

    def list_files(self) -> str:
        cap = self._caps.list_max_entries
        entries: list[str] = []
        truncated = False
        for path in sorted(self.root.rglob("*")):
            rel = self._relative(path)
            if any(part.startswith(".") for part in Path(rel).parts):
                continue
            entries.append(rel + ("/" if path.is_dir() else ""))
            if len(entries) >= cap:
                truncated = True
                break
        if not entries:
            return "（工作区为空）"
        head = f"[工作区共 {len(entries)}" + ("+ 项，已截断]" if truncated else " 项]")
        return head + "\n" + "\n".join(entries)

    def glob(self, pattern: str) -> str:
        raw = str(pattern or "").strip().lstrip("/")
        if not raw:
            raise WorkspaceError("pattern 为空")
        if ".." in Path(raw).parts:
            raise WorkspaceError(f"glob 不允许上级路径：{pattern}")
        cap = self._caps.list_max_entries
        try:
            matched = sorted(p for p in self.root.glob(raw) if p.is_file())
        except (ValueError, OSError) as exc:
            raise WorkspaceError(f"glob 失败：{exc}") from exc
        rels = [
            self._relative(p)
            for p in matched
            if not any(part.startswith(".") for part in Path(self._relative(p)).parts)
        ]
        if not rels:
            return "（无匹配）"
        truncated = len(rels) > cap
        head = f"[glob 命中 {len(rels)}" + ("，已截断]" if truncated else "]")
        return head + "\n" + "\n".join(rels[:cap])

    def _atomic_write(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if content.endswith("\n") else content + "\n"
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".wfs_", suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            Path(tmp).replace(path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise


__all__ = ["Validator", "WorkspaceCaps", "WorkspaceError", "WorkspaceFS", "render_lines"]
