#!/usr/bin/env python3
"""S219 REL 公开面 diff 门禁 v2·nexus 侧（exit 1 = 公开面变化未在 CHANGELOG 当前版本段登记）。

发版链第四对表（doc_sync_gate 三对表之后）：工作树公开导出面 vs 上一发版点
（最后一个 version≠当前的 pyproject 提交=上一发版点，当版自身面变化同窗可核验且不依赖当前版本提交已存在）
快照，增删的公开符号逐个核对 CHANGELOG 当前版本段（版本号锚定，修 v1 尾段
误读 0.1.0 的段序 bug）是否登记——缺登记即拦。v2 起面提取含文件模块
`__all__`（对齐根仓 scripts/s219_surface_census.py 口径；与 ironman/scripts/s219_rel_surface_gate.py 同构独立体=S197 双源判例，nexus 无 contracts/llms 三源，登记单源=CHANGELOG 版本段）。

用法：python scripts/s219_rel_surface_gate.py [--verbose]
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PKG = REPO / "nexus"
TOP = "nexus"


def extract_surface_from_text(text: str, mod: str) -> dict[str, set[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {mod: set()}
    reexport_map: dict[str, list[str]] = {}
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
            value = node.value
        for t in targets:
            if not isinstance(t, ast.Name) or value is None:
                continue
            if t.id == "__all__":
                names: set[str] = set()
                if isinstance(value, (ast.List, ast.Tuple)):
                    names = {e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "list" and value.args and isinstance(value.args[0], ast.Name):
                    names = set(reexport_map.get(value.args[0].id, []))
                if names:
                    out[mod] = names
            elif isinstance(value, ast.Dict):
                keys = [k.value for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                if keys:
                    reexport_map[t.id] = keys
    return out


def module_key(path: Path, root_prefix: str) -> str:
    rel = Path(path).parts
    start = rel.index(root_prefix.split("/")[0])
    parts = list(rel[start:])
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1][:-3]
    return ".".join(parts)


def collect_surface(root: Path) -> dict[str, set[str]]:
    surface: dict[str, set[str]] = {}
    for py in sorted(root.rglob("*.py")):
        if any(part in {"__pycache__"} for part in py.parts):
            continue
        rel = py.relative_to(REPO)
        got = extract_surface_from_text(py.read_text(encoding="utf-8", errors="replace"), module_key(rel, f"{TOP}/"))
        for m, names in got.items():
            surface.setdefault(m, set()).update(names)
    return surface


def collect_surface_at_commit(commit: str) -> dict[str, set[str]]:
    proc = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, f"{TOP}/"], capture_output=True, text=True, cwd=REPO)
    surface: dict[str, set[str]] = {}
    for path in proc.stdout.splitlines():
        if not path.endswith(".py") or "__pycache__" in path:
            continue
        show = subprocess.run(["git", "show", f"{commit}:{path}"], capture_output=True, text=True, cwd=REPO)
        got = extract_surface_from_text(show.stdout, module_key(Path(path), f"{TOP}/"))
        for m, names in got.items():
            surface.setdefault(m, set()).update(names)
    return surface


def find_last_release_commit(version: str) -> str | None:
    proc = subprocess.run(["git", "log", "--format=%H", "--", "pyproject.toml"], capture_output=True, text=True, cwd=REPO)
    for commit in proc.stdout.splitlines():
        if not commit.strip():
            continue
        show = subprocess.run(["git", "show", f"{commit}:pyproject.toml"], capture_output=True, text=True, cwd=REPO)
        m = re.search(r'^version\s*=\s*"([^"]+)"', show.stdout, re.MULTILINE)
        if m and m.group(1) != version:
            return commit
    return None


def diff_surface(old: dict[str, set[str]], new: dict[str, set[str]]) -> tuple[list[str], list[str]]:
    added, removed = [], []
    for mod in sorted(set(old) | set(new)):
        o = old.get(mod, set())
        n = new.get(mod, set())
        for name in sorted(n - o):
            added.append(f"{mod}:{name}")
        for name in sorted(o - n):
            removed.append(f"{mod}:{name}")
    return added, removed


def changelog_section_for(version: str) -> tuple[str | None, str]:
    changelog = REPO / "CHANGELOG.md"
    if not changelog.exists():
        return None, ""
    text = changelog.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^(?=## )", text)
    for sec in sections:
        if re.search(rf"^##\s*\[?{re.escape(version)}\]?", sec):
            return sec, "found"
    return None, "missing"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if not m:
        print("FAIL: pyproject.toml 无 version 行")
        sys.exit(1)
    version = m.group(1)

    base = find_last_release_commit(version)
    if base is None:
        print(f"SKIP: version {version} 首次出现即 HEAD（本窗为首发或历史不可考），门禁无从 diff")
        sys.exit(0)

    old_surface = collect_surface_at_commit(base)
    new_surface = collect_surface(PKG)
    added, removed = diff_surface(old_surface, new_surface)

    if not added and not removed:
        print(f"OK: 公开面零增删（vs 上一发版点 {base[:8]}）——门禁通过")
        sys.exit(0)

    section, found = changelog_section_for(version)
    if section is None:
        print(f"FAIL: CHANGELOG 无 [{version}] 版本段（公开面 diff 新增 {len(added)} / 移除 {len(removed)} 未立档）")
        if args.verbose:
            for a in added:
                print(f"  + {a}")
            for r in removed:
                print(f"  - {r}")
        sys.exit(1)

    registry_texts = [section]
    head_section = "\n".join(registry_texts)
    unregistered_add = [a for a in added if a.split(":")[-1] not in head_section]
    unregistered_rm = [r for r in removed if r.split(":")[-1] not in head_section]

    print(f"公开面 diff vs 上一发版点 {base[:8]}（{version} 发版窗）：新增 {len(added)} / 移除 {len(removed)}")
    if args.verbose:
        for a in added:
            print(f"  + {a}")
        for r in removed:
            print(f"  - {r}")
    if unregistered_add or unregistered_rm:
        print(f"FAIL: 以下公开面变化未在 CHANGELOG [{version}] 段登记：")
        for a in unregistered_add:
            print(f"  + {a}")
        for r in unregistered_rm:
            print(f"  - {r}")
        sys.exit(1)
    print("OK: 全部公开面变化已登记——门禁通过")


if __name__ == "__main__":
    main()
