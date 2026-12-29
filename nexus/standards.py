"""通用代码规范引擎（跨仓复用）：文件行数/LLM 直连/本地基建硬编码/敏感硬编码。

从 miniDeploy 的部署门禁中抽出的通用规则，去掉对平台私有依赖，供工作区各仓/CI/夜轮
以 pip 包形式复用（`from nexus.standards import run_generic`）。域规则（端口/标签/受管
依赖/节点等）仍留在 miniDeploy 部署门禁。所有检查返回 findings: list[{rule, level,
message, remediation, files}]。
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterator
from typing import Any

_PY_EXT = ".py"
_JS_EXTS = (".js", ".ts", ".tsx", ".jsx")
_BUNDLE_RE = re.compile(r"^[a-zA-Z0-9_.-]*?-all\.(?:js|css)$")
_SNAPSHOT_RE = re.compile(r"^v\d+\.\d+\.\d+(?:$|[/.])")
_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    "vendor", "logs", "data", ".trae", ".know", "migrations",
    "usercenter", "promptmanager", "nexus-ui", "backups",
}
_LIB_DIRS = {"nexus"}

_LOCAL_INFRA_RE = re.compile(
    r"(?:https?://)?(?:localhost|127\.0\.0\.1):(?:8[0-9]{3}|9[0-9]{3})"
)
_LLM_DIRECT_IMPORTS = ("import openai", "from openai", "import zhipuai", "from zhipuai")
_DIRECT_CHAT_RE = re.compile(r"/chat/completions|/v1/chat/completions")
_PERSONAL_GATEWAY_RE = re.compile(r"/api/personal/v\d+/")
_PUBLIC_GATEWAY_RE = re.compile(r"/api/gateway/v\d+/")
_APP_API_CHAT_RE = re.compile(r"/api/v\d+/chat/completions")
_GATEWAY_BASE_VAR_RE = re.compile(
    r'base_url["\']?\s*[+}]?\s*/\s*chat/completions', re.IGNORECASE
)
_LLM_SKIP_MARKERS = ("standards/", "check_standards.py", "ironman/", "nexus/")
_CONFIG_EXTS = (".yaml", ".yml", ".json", ".toml", ".ini", ".conf", ".env", ".cfg")
_SENSITIVE_KEYS = re.compile(
    r"(?:secret|password|passwd|token|api.?key|private.?key|credential|access.?key|auth.?key|dsn|app_secret)",
    re.IGNORECASE,
)


def _walk(work_dir: str, exts: tuple[str, ...]) -> Iterator[str]:
    for root, dirs, files in os.walk(work_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".") and not d.startswith("venv") and not d.startswith("apps_backup")]
        for name in files:
            if name.endswith(exts):
                yield os.path.join(root, name)


def _rel(work_dir: str, path: str) -> str:
    return os.path.relpath(path, work_dir)


def _is_test_or_script(work_dir: str, path: str) -> bool:
    rel = _rel(work_dir, path)
    name = os.path.basename(path)
    seg = {s for s in rel.split(os.sep) if s}
    if "tests" in seg or "scripts" in seg:
        return True
    if name.startswith("test_") or name.endswith("_test.py") or name.endswith("_test.ts"):
        return True
    return False


def check_code_file_length(work_dir: str, warn_lines: int = 300, block_lines: int = 400) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for path in _walk(work_dir, (_PY_EXT, *_JS_EXTS)):
        rel = _rel(work_dir, path)
        if path.endswith(".min.js") or path.endswith(".min.css"):
            continue
        if _BUNDLE_RE.match(os.path.basename(path)):
            continue
        if _SNAPSHOT_RE.match(rel.replace(os.sep, "/")):
            continue
        if "sdk" in {s for s in rel.split(os.sep) if s}:
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(300)
                f.seek(0)
                count = sum(1 for _ in f)
        except OSError:
            continue
        if "GENERATED" in head:
            continue
        if count > warn_lines:
            level = "block" if count > block_lines and not _is_test_or_script(work_dir, path) else "warn"
            findings.append({
                "rule": "code_file_length",
                "level": level,
                "message": f"{_rel(work_dir, path)} 共 {count} 行，超出规范（warn>{warn_lines}，block>{block_lines}）",
                "remediation": f"将 {_rel(work_dir, path)} 按职责拆分为多文件（api/service/infra/model），单文件不超过 {warn_lines} 行",
                "files": [path],
            })
    return findings


def check_llm_via_gateway(work_dir: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for path in _walk(work_dir, (_PY_EXT,)):
        rel = _rel(work_dir, path)
        if any(m in rel for m in _LLM_SKIP_MARKERS):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read(300000)
        except OSError:
            continue
        for imp in _LLM_DIRECT_IMPORTS:
            if f"\n{imp}" in content or content.startswith(imp):
                findings.append({
                    "rule": "llm_via_gateway",
                    "level": "block",
                    "message": f"{_rel(work_dir, path)} 直连大模型厂商 SDK（{imp}），违反 LLM 接入规范",
                    "remediation": "统一改用 nexus.LLMService / ironman 经 prompt-manager gateway 调用，禁止直接 import 厂商 SDK",
                    "files": [path],
                })
                break
        for line_no, line in enumerate(content.splitlines(), 1):
            if not _DIRECT_CHAT_RE.search(line):
                continue
            if line.strip().startswith("@") or "re.compile" in line:
                continue
            if _APP_API_CHAT_RE.search(line) or _PERSONAL_GATEWAY_RE.search(line) or _PUBLIC_GATEWAY_RE.search(line):
                continue
            if _GATEWAY_BASE_VAR_RE.search(line):
                continue
            findings.append({
                "rule": "llm_via_gateway",
                "level": "block",
                "message": f"{_rel(work_dir, path)}:{line_no} 直连 /chat/completions，违反 LLM 接入规范",
                "remediation": "改用 nexus.LLMService / ironman 经 prompt-manager gateway，禁止直连模型地址",
                "files": [path],
            })
    return findings


def check_local_infra_hardcode(work_dir: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for root, dirs, files in os.walk(work_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and d not in _LIB_DIRS and not d.startswith(".") and not d.startswith("venv") and not d.startswith("apps_backup")]
        for name in files:
            if not name.endswith(_CONFIG_EXTS):
                continue
            if name == ".env":
                continue
            path = os.path.join(root, name)
            try:
                if os.path.getsize(path) > 200 * 1024:
                    continue
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except OSError:
                continue
            for line_no, line in enumerate(content.splitlines(), 1):
                if "=" not in line and ":" not in line:
                    continue
                if "${" in line and ":-" in line:
                    continue
                if _LOCAL_INFRA_RE.search(line):
                    findings.append({
                        "rule": "no_local_infra_hardcode",
                        "level": "warn",
                        "message": f"{_rel(work_dir, path)}:{line_no} 硬编码本地基建地址：{line.strip()[:60]}",
                        "remediation": "基建地址统一经 lion infra 配置静态获取，禁止在代码/配置中写死 localhost:8xxx/9xxx",
                        "files": [path],
                    })
    return findings


def _walk_config_files(work_dir: str) -> Iterator[tuple[str, str]]:
    for root, dirs, files in os.walk(work_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".") and not d.startswith("apps_backup")]
        for name in files:
            if not name.endswith(_CONFIG_EXTS):
                continue
            if name == ".env":
                continue
            path = os.path.join(root, name)
            try:
                if os.path.getsize(path) > 200 * 1024:
                    continue
                yield path, open(path, "r", encoding="utf-8", errors="ignore").read()
            except OSError:
                continue


def check_sensitive_hardcode(work_dir: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for path, content in _walk_config_files(work_dir):
        rel = os.path.relpath(path, work_dir)
        for line_no, line in enumerate(content.splitlines(), 1):
            if "=" not in line:
                continue
            key_part = line.split("=", 1)[0].strip().strip('"').strip("'")
            if not _SENSITIVE_KEYS.search(key_part):
                continue
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            if not value or value.startswith("${") or value in ("''", '""'):
                continue
            findings.append({
                "rule": "no_sensitive_hardcode",
                "level": "block",
                "message": f"{rel}:{line_no} 敏感键 {key_part} 疑似硬编码明文",
                "files": [path],
            })
    return findings


def run_generic(work_dir: str, warn_lines: int = 300, block_lines: int = 400) -> list[dict[str, Any]]:
    """执行全部通用规则，返回合并 findings（不做 level 过滤，调用方决定 block/warn）。"""
    findings: list[dict[str, Any]] = []
    findings.extend(check_code_file_length(work_dir, warn_lines, block_lines))
    findings.extend(check_llm_via_gateway(work_dir))
    findings.extend(check_local_infra_hardcode(work_dir))
    findings.extend(check_sensitive_hardcode(work_dir))
    return findings
