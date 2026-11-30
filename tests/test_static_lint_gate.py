"""静态 lint 门挂载（S231·F821+F401 双断言）。

原语单源=根仓 scripts/static_gate.py（S227 刀1 舰队化+S231 F401 选择性模式），
本文件只是挂载声明；原语缺失时显式红，严禁 skip 静默放行。
F401 固定豁免：__init__.py 面再导出（库仓门面契约）+行级 # noqa（M8 保活断言/兼容桥）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_PRIMITIVE = Path(__file__).resolve().parents[2] / "scripts" / "static_gate.py"
SCAN_TARGETS = ("nexus",)


def _load_primitive() -> object:
    if not _PRIMITIVE.exists():
        raise AssertionError(f"静态 lint 门原语缺失：{_PRIMITIVE}（防线失效禁止放行）")
    spec = importlib.util.spec_from_file_location("static_gate", _PRIMITIVE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_undefined_names() -> None:
    hits = _load_primitive().find_undefined_names(REPO_ROOT, SCAN_TARGETS)  # type: ignore[attr-defined]
    assert hits == [], (
        "存在未定义名（NameError 级隐患，#68/#1177/#1193 同型雷）：\n" + "\n".join(hits)
    )


def test_no_unused_imports() -> None:
    hits = _load_primitive().find_unused_imports(REPO_ROOT, SCAN_TARGETS)  # type: ignore[attr-defined]
    assert hits == [], (
        "存在死 import（F401，__init__ 面再导出与 # noqa 行已豁免）：\n" + "\n".join(hits)
    )
