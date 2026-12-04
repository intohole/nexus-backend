"""3D 程序化通道沙箱代码静态预检守卫（一句话→3D 原语，2026-12-04）.

LLM 直出自包含 three.js HTML 的生成端降噪层：URL 白名单 + 黑 API/逃逸面
词法扫描 + 开头形态/预算/完成信号检查，命中即打回重写。tutorCrew
viz_guard（2D 语料版）的 3D 语料适配单源：场景图惯用命名 parent/top/self
经「危险成员访问收窄白名单」豁免（parent.add() 放行、parent.document 拦截）。
安全边界不在本层（词法可被拼接绕过）：边界 = 消费方 iframe sandbox
（opaque origin）+ srcdoc 注入 meta CSP（connect-src 'none' 断网络外呼）。
"""

from __future__ import annotations

import re

from nexus.logging import get_logger

logger = get_logger("nexus.three_d_guard")

THREE_D_HTML_MAX_CHARS = 12000
THREE_D_HTML_MIN_CHARS = 200
DONE_SIGNAL = "data-3d-done"

ALLOWED_URL_PREFIXES = (
    "https://cdn.jsdmirror.com/npm/three@0.170.0/",
)

_URL_RE = re.compile(r"""["']((?:https?:)?//[^"'\s<>]{4,})["']""")

_ESCAPE_MEMBER_RE = re.compile(
    r"(?:parent|top|self)\s*\.\s*"
    r"(?:document|location|window|frames|top|self|postMessage|eval|close|focus|opener|parent)"
)

_BLOCKED_PATTERNS: tuple[tuple[str, str], ...] = (
    ("fetch", r"\bfetch\s*\("),
    ("XMLHttpRequest", r"\bXMLHttpRequest\b"),
    ("WebSocket", r"\bWebSocket\b"),
    ("EventSource", r"\bEventSource\b"),
    ("sendBeacon", r"\bsendBeacon\b"),
    ("importScripts", r"\bimportScripts\b"),
    ("eval", r"\beval\s*\("),
    ("new Function", r"new\s+Function\b"),
    ("Worker", r"(?:new\s+Worker|SharedWorker|ServiceWorker|navigator\.serviceWorker|serviceWorker)"),
    ("localStorage", r"\blocalStorage\b"),
    ("sessionStorage", r"\bsessionStorage\b"),
    ("indexedDB", r"\bindexedDB\b"),
    ("caches", r"\bcaches\b"),
    ("document.cookie", r"document\s*\.\s*cookie"),
    ("window.top", r"window\s*\.\s*top\b"),
    ("window.parent", r"window\s*\.\s*parent\b"),
    ("window.opener", r"window\s*\.\s*opener\b"),
    ("location", r"\blocation\s*[.=\[]"),
    ("<iframe", r"<\s*iframe\b"),
    ("<object", r"<\s*object\b"),
    ("<embed", r"<\s*embed\b"),
    ("<form", r"<\s*form\b"),
    ("crossOrigin", r"\bcrossOrigin\s*="),
)


class ThreeDGuardError(ValueError):
    pass


def _check_urls(html: str) -> None:
    for match in _URL_RE.finditer(html):
        url = match.group(1)
        if url.startswith("//"):
            url = "https:" + url
        if not url.startswith(ALLOWED_URL_PREFIXES):
            raise ThreeDGuardError(f"外链地址不在白名单（仅 three@0.170.0 @cdn.jsdmirror.com）：{url[:80]}")


def check_html(html: str, max_chars: int = THREE_D_HTML_MAX_CHARS) -> None:
    text = str(html or "")
    if not text.strip():
        raise ThreeDGuardError("html 为空")
    stripped = text.lstrip()
    if not (stripped.startswith("<!DOCTYPE") or stripped.startswith("<!doctype") or stripped.startswith("<html")):
        raise ThreeDGuardError("输出必须以 <!DOCTYPE html> 或 <html> 开头，不要带任何说明文字或 markdown 围栏")
    if len(text) > max_chars:
        raise ThreeDGuardError(f"html 超长（{len(text)} > {max_chars} 字符），请精简场景结构或拆分动画逻辑")
    if len(text) < THREE_D_HTML_MIN_CHARS:
        raise ThreeDGuardError(f"html 过短（{len(text)} < {THREE_D_HTML_MIN_CHARS} 字符），疑似未完成场景")
    _check_urls(text)
    for label, pattern in _BLOCKED_PATTERNS:
        if re.search(pattern, text):
            raise ThreeDGuardError(f"检测到禁用 API 或标签：{label}（3D 代码只允许页内渲染与轻交互）")
    if _ESCAPE_MEMBER_RE.search(text):
        raise ThreeDGuardError("检测到跨 frame 逃逸面访问（parent/top/self 的危险成员），场景图对象请避免命名 parent/top/self")
    if DONE_SIGNAL not in text:
        raise ThreeDGuardError(
            f"缺渲染完成信号：首帧渲染成功后必须执行 document.body.setAttribute('{DONE_SIGNAL}','1')"
        )
