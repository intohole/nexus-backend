"""agent_toolkit 守底：真实文件读/写/补丁/越界/唯一命中/grep/glob + 工具并发声明与回喂。"""
from __future__ import annotations

import pytest

from nexus.agent_toolkit import WorkspaceError, WorkspaceFS, build_workspace_registry

pytestmark = pytest.mark.asyncio


async def test_read_pagination_and_continuation(tmp_path):
    fs = WorkspaceFS(tmp_path)
    fs.write("a.txt", "\n".join(f"l{i}" for i in range(5)))
    out = fs.read("a.txt", 0, 2)
    assert "1->l0" in out and "2->l1" in out and "续读 offset=2" in out
    tail = fs.read("a.txt", 4, 10)
    assert "5->l4" in tail and "续读" not in tail


async def test_write_atomic_overwrite(tmp_path):
    fs = WorkspaceFS(tmp_path)
    fs.write("d/x.js", "a")
    fs.write("d/x.js", "b")
    assert (tmp_path / "d" / "x.js").read_text(encoding="utf-8").strip() == "b"


async def test_path_traversal_rejected(tmp_path):
    fs = WorkspaceFS(tmp_path / "root")
    with pytest.raises(WorkspaceError):
        fs.read("../secret.txt")
    with pytest.raises(WorkspaceError):
        fs.write("../evil.js", "x")


async def test_apply_patch_unique_only(tmp_path):
    fs = WorkspaceFS(tmp_path)
    fs.write("m.js", "a\nb\na\n")
    with pytest.raises(WorkspaceError):
        fs.apply_patch("m.js", "a", "z")
    with pytest.raises(WorkspaceError):
        fs.apply_patch("m.js", "nope", "z")
    assert "已更新" in fs.apply_patch("m.js", "b", "B")
    assert (tmp_path / "m.js").read_text(encoding="utf-8").count("B") == 1


async def test_validator_hook_blocks_write(tmp_path):
    def validate(rel: str, content: str) -> tuple[bool, str]:
        if "BAD" in content:
            return False, "含违禁词"
        return True, ""

    fs = WorkspaceFS(tmp_path, validator=validate)
    with pytest.raises(WorkspaceError):
        fs.write("a.js", "BAD")
    assert "已写入" in fs.write("a.js", "ok")


async def test_grep_and_glob(tmp_path):
    fs = WorkspaceFS(tmp_path)
    fs.write("a.py", "import os\nprint(1)")
    fs.write("sub/b.py", "x = 1\nprint(2)")
    grep_out = fs.grep(r"print\(")
    assert "a.py:2" in grep_out and "sub/b.py:2" in grep_out
    assert "sub/b.py" in fs.glob("**/*.py")


async def test_registry_concurrency_declarations(tmp_path):
    fs = WorkspaceFS(tmp_path)
    reg = build_workspace_registry(fs)
    for name in ("read_file", "list_files", "grep", "glob"):
        tool = reg.get(name)
        assert tool is not None
        assert tool.concurrency_safe is True and tool.readonly is True
    for name in ("write_file", "apply_patch"):
        tool = reg.get(name)
        assert tool is not None
        assert tool.concurrency_safe is False and tool.readonly is False


async def test_tool_handler_end_to_end(tmp_path):
    fs = WorkspaceFS(tmp_path)
    reg = build_workspace_registry(fs)
    write = await reg.get("write_file").execute(path="g.js", content="hello\nworld")
    assert "已写入" in write
    read = await reg.get("read_file").execute(path="g.js")
    assert "1->hello" in read
    patched = await reg.get("apply_patch").execute(path="g.js", old="world", new="WORLD")
    assert "已更新" in patched
    miss = await reg.get("apply_patch").execute(path="g.js", old="zzz", new="q")
    assert "操作失败" in miss


def _arcade_render_lines(rel: str, text: str, offset: int, limit: int, max_lines: int, max_bytes: int) -> str:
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


async def test_render_lines_parity_with_arcade_paradigm():
    from nexus.agent_toolkit import render_lines

    samples = ["", "one", "\n".join(f"row{i}" for i in range(50)), "中文\n第二行\n第三行"]
    cases = [(0, 2), (0, 200), (5, 3), (49, 10), (100, 5), (0, 0)]
    for text in samples:
        for offset, limit in cases:
            expect = _arcade_render_lines("f.js", text, offset, limit, 2000, 50000)
            got = render_lines("f.js", text, offset, limit, 2000, 50000)
            assert got == expect, f"parity mismatch text={text!r} offset={offset} limit={limit}"

