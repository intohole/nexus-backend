from __future__ import annotations

import re
import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_version_matches_latest_changelog() -> None:
    version = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    changelog = (_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    assert match, "CHANGELOG 缺少版本段"
    assert match.group(1) == version, (
        f"版本双源漂移：pyproject={version} / CHANGELOG 顶段={match.group(1)}——发版须同步两处"
    )
