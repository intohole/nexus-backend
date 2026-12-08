"""上下文优化：token 估算、上下文裁剪与历史压缩。"""
from __future__ import annotations

import re

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]+")

CONCISENESS_HINT = (
    "回答直击要点，禁止寒暄/过渡句/总结性废话，禁止'好的/当然/综上所述'。"
)

JSON_ONLY_HINT = (
    "严格只输出合法JSON，不要markdown代码块，不要JSON之外的任何文字或解释。"
)

DEFAULT_TOKEN_BUDGET: int = 2500


def estimate_tokens(text: str) -> int:
    """CJK感知的token粗估：中文按字、英文按词、数字/符号按字符。

    口径豁免登记（r149 F-7 复审席）：本估算器与 ironman 契约 1 单源
    （ironman.memory.base.estimate_text_tokens）分叉是有意豁免——消费域=历史窗口
    裁剪的相对量比较（同器自洽即可），非预算判定/计费面；换算关系 CJK 侧两者同为
    1 字/token，拉丁/符号口径不同。禁把本函数用于预算判定，禁与契约 1 互相对齐。
    """
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    words = len(ASCII_WORD_RE.findall(text))
    other = len(text) - cjk - sum(len(m) for m in ASCII_WORD_RE.findall(text))
    return cjk + words + other


def trim_context(text: str, max_tokens: int = DEFAULT_TOKEN_BUDGET) -> str:
    """智能截断：保留头部指令与尾部结论，丢弃中间冗余，超裁自动降级。"""
    if not text or estimate_tokens(text) <= max_tokens:
        return text
    budget = max(max_tokens, 64)
    head_budget = budget * 2 // 3
    tail_budget = budget - head_budget
    head = _slice_by_budget(text, head_budget, from_start=True)
    tail = _slice_by_budget(text, tail_budget, from_start=False)
    marker = "\n...[已省略中间N字]...\n"
    return head + marker + tail


def _history_turn_groups(history: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """按 user 行切轮组：user 起新组、后续 assistant 并入；开头孤儿 assistant 行丢弃
    （无 user 语境，输出首条恒 user）。"""
    groups: list[list[dict[str, str]]] = []
    for msg in history:
        if str(msg.get("role", "")) == "user":
            groups.append([msg])
        elif groups:
            groups[-1].append(msg)
    return groups


def _groups_tokens(groups: list[list[dict[str, str]]]) -> int:
    return sum(estimate_tokens(str(m.get("content", ""))) for group in groups for m in group)


_MIDDLE_MARKER_TEMPLATE = "\n...[已省略中间{omitted}字]...\n"


def _truncate_content(text: str, max_tokens: int) -> str:
    if estimate_tokens(text) <= max_tokens:
        return text
    budget = max(max_tokens, 16)
    marker_tokens = estimate_tokens(_MIDDLE_MARKER_TEMPLATE.format(omitted=len(text)))
    usable = max(1, budget - marker_tokens)
    head_budget = max(1, usable * 2 // 3)
    tail_budget = max(0, usable - head_budget)
    head = _slice_by_budget(text, head_budget, from_start=True)
    tail = _slice_by_budget(text, tail_budget, from_start=False) if tail_budget else ""
    omitted = max(0, len(text) - len(head) - len(tail))
    return head + _MIDDLE_MARKER_TEMPLATE.format(omitted=omitted) + tail


def _fit_latest_group(group: list[dict[str, str]], budget: int) -> list[dict[str, str]]:
    if _groups_tokens([group]) <= budget:
        return group
    texts = [str(m.get("content", "")) for m in group]
    shares = [max(1, estimate_tokens(text)) for text in texts]
    while sum(shares) > budget:
        widest = max(range(len(shares)), key=lambda i: shares[i])
        if shares[widest] <= 1:
            break
        shares[widest] = max(1, shares[widest] - (sum(shares) - budget))
    fitted: list[dict[str, str]] = [
        {**message, "content": text if estimate_tokens(text) <= share else _truncate_content(text, share)}
        for message, text, share in zip(group, texts, shares)
    ]
    while _groups_tokens([fitted]) > budget:
        sizes = [estimate_tokens(str(m.get("content", ""))) for m in fitted]
        widest = max(range(len(sizes)), key=lambda i: sizes[i])
        if sizes[widest] <= 1:
            break
        target = max(1, sizes[widest] - (_groups_tokens([fitted]) - budget))
        fitted[widest] = {
            **fitted[widest],
            "content": _truncate_content(str(fitted[widest].get("content", "")), target),
        }
        if estimate_tokens(str(fitted[widest].get("content", ""))) >= sizes[widest]:
            break
    return fitted


def compact_history(
    history: list[dict[str, str]],
    max_turns: int = 6,
    max_tokens: int = DEFAULT_TOKEN_BUDGET,
) -> list[dict[str, str]]:
    """前缀稳定裁剪（r149 K-01，ironman llms.txt 缓存规则④「优先砍半或成簇淘汰，
    不逐轮滑一格」直兑）。

    追加式保留全部历史直至超限——相邻请求 wire 前缀逐字节稳定（DeepSeek 前缀缓存
    从 token 0 全 miss 的 K-01 病灶根修，r280 实锚「相邻轮公共前缀 0/12 行」）。
    超限边界=量子对齐（q=max(2, max_turns//2)）：head=q·floor((n-max_turns)/q)，
    饱和区 miss 频率=每 q 轮一次（cap6→每 3 轮/cap8→每 4 轮；旧形态=每轮必 miss），
    未超 max_turns 区间逐字节追加式零 miss。软帽过冲有界（≤max_turns+q-1 轮）。
    token 门同样量子步进（r149 F-2 复审席：即时总量重算的砍半在 token 饱和域每轮
    滑头——head 沿 q 的倍数推进至 token 门收敛，切点恒落量子边界）；floor=最新轮组
    仍超预算 → 保留最新轮并对其内容做带标记的均衡截断（不再全弃历史）。首条恒为
    user 行（旧 docstring 声称但未实现，本版实现并守底）。
    """
    if not history:
        return history
    budget = max(max_tokens, 64)
    groups = _history_turn_groups(history)
    quantum = max(2, max_turns // 2)
    n = len(groups)
    head = quantum * ((n - max_turns) // quantum) if n > max_turns else 0
    while head + quantum <= n and _groups_tokens(groups[head:]) > budget:
        head += quantum
    kept = groups[head:]
    if not kept:
        return []
    if _groups_tokens(kept) > budget:
        return _fit_latest_group(groups[-1], budget)
    return [msg for group in kept for msg in group]


def _slice_by_budget(text: str, budget: int, from_start: bool) -> str:
    if budget <= 0:
        return ""
    if from_start:
        return _leading(text, budget)
    return _trailing(text, budget)


def _leading(text: str, budget: int) -> str:
    acc: list[str] = []
    total = 0
    for ch in text:
        cost = 1 if CJK_RE.match(ch) else (1 if ch.isalnum() else 0)
        if cost == 0:
            continue
        if total + cost > budget:
            break
        total += cost
        acc.append(ch)
    return "".join(acc)


def _trailing(text: str, budget: int) -> str:
    acc: list[str] = []
    total = 0
    for ch in reversed(text):
        cost = 1 if CJK_RE.match(ch) else (1 if ch.isalnum() else 0)
        if cost == 0:
            continue
        if total + cost > budget:
            break
        total += cost
        acc.append(ch)
    return "".join(reversed(acc))


__all__ = [
    "CONCISENESS_HINT",
    "JSON_ONLY_HINT",
    "DEFAULT_TOKEN_BUDGET",
    "estimate_tokens",
    "trim_context",
    "compact_history",
]
