"""S219 REL 公开面门禁测试化（CHANGELOG [1.204.0] 契约）：exit 0=零增删/全登记/SKIP，exit 1=未登记拦截。"""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_rel_surface_gate_passes() -> None:
    proc = subprocess.run(
        ["python3", str(REPO / "scripts" / "s219_rel_surface_gate.py")],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert proc.returncode in {0}, f"REL 门禁未通过（exit={proc.returncode}）:\n{proc.stdout}\n{proc.stderr}"
    assert "FAIL" not in proc.stdout
