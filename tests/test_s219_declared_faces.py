"""r275 公开面声明守底：抽样新声明符号在模块 __all__ 且 getattr 可达（防声明面被静默撤除）。"""
from __future__ import annotations

import importlib

SAMPLES: list[tuple[str, str]] = [
    ("nexus.backup", "table_count"),
    ("nexus.backup", "backup_cli"),
    ("nexus.backup_shim", "BackupShim"),
    ("nexus.notify", "try_send"),
    ("nexus.notify", "register_notify_proxy"),
    ("nexus.notify", "async_init_notify_client"),
    ("nexus.notify", "unread_status"),
    ("nexus.notify_api", "notify_task_result"),
    ("nexus.crontab", "CronScheduler"),
    ("nexus.crontab", "next_run_at"),
    ("nexus.user_auth", "create_user_auth"),
    ("nexus.user_auth", "get_bearer_token"),
    ("nexus.errors", "NexusError"),
    ("nexus.errors", "RateLimitError"),
    ("nexus.repository", "paginate_skip"),
    ("nexus.internal_endpoints", "require_service_token"),
    ("nexus.untrusted", "wrap_untrusted"),
    ("nexus.upload", "read_upload_with_limit"),
    ("nexus.usage_ledger", "UsageLedgerRow"),
    ("nexus.usage_ledger", "record_usage"),
    ("nexus.wanxiang", "make_uploads_router"),
    ("nexus.auth", "get_auth_deps"),
    ("nexus.harness", "parse_action"),
    ("nexus.mountain", "get_moutain_client"),
    ("nexus.export", "file_download_response"),
    ("nexus.file_lifecycle", "FileFace"),
    ("nexus.llm_rate_limiter", "get_llm_rate_limiter"),
    ("nexus.defaults", "BOOTSTRAP_SERVICE_URLS"),
    ("nexus.user_display", "mask_email"),
    ("nexus.context", "set_request_context"),
    ("nexus.longtask", "make_journal"),
    ("nexus.response", "paginate_response"),
]


def test_declared_faces_resolvable() -> None:
    missing: list[str] = []
    for mod_name, symbol in SAMPLES:
        mod = importlib.import_module(mod_name)
        exported = set(getattr(mod, "__all__", []))
        if symbol not in exported:
            missing.append(f"{mod_name}.__all__ 缺 {symbol}")
        if not hasattr(mod, symbol):
            missing.append(f"{mod_name} 命名空间无 {symbol}")
    assert not missing, "声明面回潮:\n" + "\n".join(missing)
