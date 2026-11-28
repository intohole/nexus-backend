from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def anyio_backend() -> str:
    """单 asyncio 后端钉死（r277，S195 根因清偿）：trio 在场时 pytest-anyio
    对 anyio 测试双后端参数化，收集数随环境漂移 ±119（[trio] 后缀项）——
    跨会话/跨节点收集数对账以同口径差分为准，后端面单源。"""
    return "asyncio"
