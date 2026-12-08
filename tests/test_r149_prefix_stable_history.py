"""r149 刀5（K-01）：compact_history 前缀稳定裁剪守底。

病灶（r280 K-01 实锚「相邻轮公共前缀 0/12 行」）：旧实现每请求从尾部按
max_turns×2/max_tokens 重拟合，相邻请求历史头部必然漂移=DeepSeek 前缀缓存
从 token 0 全 miss。新语义（llms.txt 缓存规则④）：追加式保留至超限，超限
（轮数或 token 任一门）最老侧砍半成簇，miss 只发生在砍半事件之间。
判定注册（R2/R4）：预算内（≤2×max_turns 且 ≤max_tokens）新旧恒等；floor=
最新轮仍超预算时保留最新轮并带截断标记（不再全弃）；开头孤儿 assistant 行丢弃，首条恒 user。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nexus.llm_optimizer import compact_history, estimate_tokens


def _turn(i: int, size: int = 10) -> list[dict[str, str]]:
    return [
        {"role": "user", "content": f"问题{i}" + "问" * size},
        {"role": "assistant", "content": f"回答{i}" + "答" * size},
    ]


def _grow(turns: int, size: int = 10) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for i in range(turns):
        rows.extend(_turn(i, size))
    return rows


def test_below_limit_output_equals_input():
    """预算内零漂移：未超轮数门且未超 token 门=全保留（与旧语义恒等）。"""
    history = _grow(5)
    assert compact_history(history, max_turns=6, max_tokens=2500) == history


def test_prefix_stable_between_halving_events():
    """前缀稳定：追加轮次不触发砍半时，相邻两次裁剪输出前缀逐字节恒等。"""
    kept_prev: list[dict[str, str]] | None = None
    for turns in range(1, 9):
        history = _grow(turns)
        kept = compact_history(history, max_turns=6, max_tokens=200)
        if kept_prev is not None and kept != kept_prev:
            # 只允许两种变化：尾部追加（kept_prev 是 kept 前缀）或砍半事件
            is_append = kept[: len(kept_prev)] == kept_prev
            is_halving = len(kept) < len(kept_prev)
            assert is_append or is_halving, "出现既非追加也非砍半的逐轮滑窗漂移"
        kept_prev = kept


def test_no_per_turn_head_drift():
    """K-01 主断言：增长序列中相邻请求历史头部行恒等（直到砍半事件）。"""
    prev_head: str | None = None
    halvings = 0
    for turns in range(1, 15):
        kept = compact_history(_grow(turns), max_turns=6, max_tokens=120)
        if not kept:
            continue
        head = str(kept[0]["content"])
        if prev_head is not None and head != prev_head:
            halvings += 1
        prev_head = head
        assert kept[0]["role"] == "user", "砍半后首条必须为 user 行"
    assert halvings >= 1, "长序列应至少发生一次砍半（测试自证）"


def test_over_limit_respects_turn_cap_and_token_budget():
    """超限砍半后：轮数 ≤max_turns 且 token ≤预算（双门收敛）。"""
    history = _grow(20, size=60)
    kept = compact_history(history, max_turns=6, max_tokens=300)
    turns = sum(1 for row in kept if row["role"] == "user")
    assert turns <= 6
    assert estimate_tokens("".join(str(r["content"]) for r in kept)) <= 300
    assert kept[-1]["content"].startswith("回答19"), "必须保留最新轮"


def test_floor_single_oversized_turn_keeps_latest_with_marker():
    """floor：最新轮组仍超预算 → 保留最新轮并带明确截断标记（不再全弃历史）。"""
    history = [{"role": "user", "content": "超" * 500}, {"role": "assistant", "content": "答" * 500}]
    kept = compact_history(history, max_turns=6, max_tokens=100)
    assert kept, "最新轮超预算不得整段丢弃"
    assert kept[0]["role"] == "user"
    assert any("已省略中间" in str(row.get("content", "")) for row in kept), "截断必须带模型可见标记"
    assert estimate_tokens("".join(str(r["content"]) for r in kept)) <= 100


def test_orphan_assistant_head_dropped_first_row_is_user():
    """开头孤儿 assistant 行丢弃（无 user 语境），输出首条恒 user。"""
    history = [{"role": "assistant", "content": "孤儿回答"}, *_turn(0)]
    kept = compact_history(history, max_turns=6, max_tokens=2500)
    assert kept[0]["role"] == "user"
    assert all("孤儿" not in str(r["content"]) for r in kept)


def test_resumeai_shape_regression_matrix():
    """R11：resumeAI 消费形态（max_turns=8/max_tokens=3200）进守底矩阵。

    软帽过冲有界（R2 声明）：量子对齐边界下保留轮数 ≤ max_turns + q - 1
    （q=max(2, max_turns//2)），换取饱和区 miss 频率每 q 轮一次。
    """
    history = _grow(30, size=40)
    kept = compact_history(history, max_turns=8, max_tokens=3200)
    turns = sum(1 for row in kept if row["role"] == "user")
    soft_cap = 8 + max(2, 8 // 2) - 1
    assert turns <= soft_cap
    assert turns <= 2 * 8, "硬上限=2×max_turns（防过冲失控）"
    assert estimate_tokens("".join(str(r["content"]) for r in kept)) <= 3200
    assert kept[-1]["role"] == "assistant"


def test_halving_keeps_latest_turns():
    history = _grow(12)
    kept = compact_history(history, max_turns=4, max_tokens=200)
    assert kept[-1]["content"].startswith("回答11")
    assert any(str(r["content"]).startswith("问题11") for r in kept)


def test_token_gate_quantum_aligned_in_saturated_regime():
    """F-3（复审席 P2）：token 门量子步进——token 饱和域头部移动每 q 轮至多一次
    （旧砍半形态=即时总量重算每轮滑头，K-01 病灶在 token 域复发）。"""
    def _big_turn(i: int) -> list[dict[str, str]]:
        return [
            {"role": "user", "content": f"问题{i}" + "内容" * 150},
            {"role": "assistant", "content": f"回答{i}" + "内容" * 150},
        ]

    prev_head: str | None = None
    moves = 0
    nonempty = 0
    for n in range(1, 17):
        history: list[dict[str, str]] = []
        for i in range(n):
            history.extend(_big_turn(i))
        kept = compact_history(history, max_turns=6, max_tokens=2200)
        if not kept:
            continue
        nonempty += 1
        head = str(kept[0]["content"])
        if prev_head is not None and head != prev_head:
            moves += 1
        prev_head = head
    assert nonempty >= 3, "测试自证：饱和域应多为非空窗"
    assert moves <= nonempty // 3, "token 门切点未落量子边界（每轮滑头=F-3 病灶复发）"
