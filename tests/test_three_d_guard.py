import pytest

from nexus.three_d_guard import (
    DONE_SIGNAL,
    THREE_D_HTML_MAX_CHARS,
    ThreeDGuardError,
    check_html,
)

BASE = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<script type="module">
import * as T from 'https://cdn.jsdmirror.com/npm/three@0.170.0/build/three.module.js';
const scene = new T.Scene();
document.body.setAttribute('{DONE_SIGNAL}','1');
</script></body></html>"""


def test_ok_minimal() -> None:
    check_html(BASE)


def test_ok_scene_graph_parent_naming() -> None:
    html = BASE.replace(
        "const scene = new T.Scene();",
        "const scene = new T.Scene();\nconst parent = new T.Group();\nparent.add(new T.Mesh(new T.BoxGeometry()));\nscene.add(parent);",
    )
    check_html(html)


def test_reject_escape_member() -> None:
    for snippet in ("parent.document.title", "top.location", "parent.postMessage('x','*')", "window.parent.location"):
        html = BASE.replace("const scene = new T.Scene();", f"const scene = new T.Scene();\n{snippet};")
        with pytest.raises(ThreeDGuardError, match="逃逸面|禁用 API"):
            check_html(html)


def test_reject_fetch() -> None:
    html = BASE.replace("const scene = new T.Scene();", "const scene = new T.Scene();\nawait fetch('/x');")
    with pytest.raises(ThreeDGuardError, match="fetch"):
        check_html(html)


def test_reject_external_url() -> None:
    html = BASE.replace("https://cdn.jsdmirror.com/npm/three@0.170.0/build/three.module.js", "https://evil.example.com/three.js")
    with pytest.raises(ThreeDGuardError, match="白名单"):
        check_html(html)


def test_reject_missing_done_signal() -> None:
    html = BASE.replace(f"document.body.setAttribute('{DONE_SIGNAL}','1');", "")
    with pytest.raises(ThreeDGuardError, match="渲染完成信号"):
        check_html(html)


def test_reject_over_budget() -> None:
    html = BASE + "<!--" + "x" * THREE_D_HTML_MAX_CHARS + "-->"
    with pytest.raises(ThreeDGuardError, match="超长"):
        check_html(html)


def test_reject_too_short() -> None:
    with pytest.raises(ThreeDGuardError, match="过短"):
        check_html(f"<html><body>{DONE_SIGNAL}</body></html>")


def test_reject_crossorigin() -> None:
    html = BASE.replace("const scene = new T.Scene();", "const scene = new T.Scene();\nloader.crossOrigin = 'anonymous';")
    with pytest.raises(ThreeDGuardError, match="crossOrigin"):
        check_html(html)
