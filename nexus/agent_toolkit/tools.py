"""把 WorkspaceFS 绑成 ironman 工具面：读族并发安全只读、写族独占（并发声明对齐 DSH）。"""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from ironman.tools.base import ToolParameter
from ironman.tools.function_tool import FunctionTool
from ironman.tools.registry import ToolRegistry

from nexus.agent_toolkit.workspace import WorkspaceError, WorkspaceFS

Handler = Callable[..., str]


async def _run(fn: Handler, *args: object) -> str:
    try:
        return await asyncio.to_thread(fn, *args)
    except WorkspaceError as exc:
        return f"操作失败：{exc}"


def _read_file(fs: WorkspaceFS) -> FunctionTool:
    async def read_file(path: str, offset: int = 0, limit: int = 0) -> str:
        return await _run(fs.read, path, offset, limit)

    return FunctionTool(
        name="read_file",
        description=(
            "读工作区文本文件（按行分页，行号前缀 N->原文；大文件先 grep 定位再读）。"
            "回执头「共 N 行；显示第 a-b 行；续读 offset=b」表明本次区间，续读传 offset=b。"
        ),
        handler=read_file,
        parameters=[
            ToolParameter(name="path", type="string", description="工作区相对路径", required=True),
            ToolParameter(name="offset", type="integer", description="起始行下标（0 基），默认 0", required=False, default="0"),
            ToolParameter(name="limit", type="integer", description="本次最多返回行数，0=用默认档", required=False, default="0"),
        ],
        concurrency_safe=True,
        readonly=True,
    )


def _list_files(fs: WorkspaceFS) -> FunctionTool:
    async def list_files() -> str:
        return await _run(fs.list_files)

    return FunctionTool(
        name="list_files",
        description="列出工作区全部文件与目录（相对路径，目录带 / 尾）。写前先看有哪些文件。",
        handler=list_files,
        parameters=[],
        concurrency_safe=True,
        readonly=True,
    )


def _grep(fs: WorkspaceFS) -> FunctionTool:
    async def grep(pattern: str, glob: str = "") -> str:
        return await _run(fs.grep, pattern, glob)

    return FunctionTool(
        name="grep",
        description=(
            "在工作区文本文件里按正则搜索，返回 文件:行号:内容。可传 glob 限定文件子集（如 *.js）。"
            "部分文件不可读时会标注搜索不完整——不要把无匹配当作绝对不存在。"
        ),
        handler=grep,
        parameters=[
            ToolParameter(name="pattern", type="string", description="正则表达式", required=True),
            ToolParameter(name="glob", type="string", description="可选文件名通配，如 *.js", required=False, default=""),
        ],
        concurrency_safe=True,
        readonly=True,
    )


def _glob(fs: WorkspaceFS) -> FunctionTool:
    async def glob(pattern: str) -> str:
        return await _run(fs.glob, pattern)

    return FunctionTool(
        name="glob",
        description="按 glob 通配（支持 ** 递归，如 **/*.js）列出匹配的文件相对路径。",
        handler=glob,
        parameters=[
            ToolParameter(name="pattern", type="string", description="glob 模式，如 src/**/*.py", required=True),
        ],
        concurrency_safe=True,
        readonly=True,
    )


def _write_file(fs: WorkspaceFS) -> FunctionTool:
    async def write_file(path: str, content: str) -> str:
        return await _run(fs.write, path, content)

    return FunctionTool(
        name="write_file",
        description=(
            "写入/覆盖一个文件（content=完整文件全文，不是片段；不带 markdown 围栏）。"
            "原子落盘，路径须在工作区内。局部修改优先用 apply_patch 而非整份重写。"
        ),
        handler=write_file,
        parameters=[
            ToolParameter(name="path", type="string", description="工作区相对路径", required=True),
            ToolParameter(name="content", type="string", description="完整文件内容全文", required=True),
        ],
        concurrency_safe=False,
    )


def _apply_patch(fs: WorkspaceFS) -> FunctionTool:
    async def apply_patch(path: str, old: str, new: str) -> str:
        return await _run(fs.apply_patch, path, old, new)

    return FunctionTool(
        name="apply_patch",
        description=(
            "唯一片段替换：old 必须是要被替换的原文唯一片段（命中 0 次或多次都会被拒）。"
            "改前先用 read_file/grep 确认原文，避免误改。"
        ),
        handler=apply_patch,
        parameters=[
            ToolParameter(name="path", type="string", description="工作区相对路径", required=True),
            ToolParameter(name="old", type="string", description="被替换的原文唯一片段", required=True),
            ToolParameter(name="new", type="string", description="替换后的新片段", required=True),
        ],
        concurrency_safe=False,
    )


def build_workspace_tools(fs: WorkspaceFS) -> list[FunctionTool]:
    return [
        _read_file(fs),
        _list_files(fs),
        _grep(fs),
        _glob(fs),
        _write_file(fs),
        _apply_patch(fs),
    ]


def build_workspace_registry(fs: WorkspaceFS, *, names: frozenset[str] | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in build_workspace_tools(fs):
        if names is None or tool.name in names:
            registry.register(tool)
    return registry


__all__ = ["build_workspace_registry", "build_workspace_tools"]
