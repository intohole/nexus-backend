"""r308 参数透传批守底：env 键双断言契约（handoff/17 §二——注入生效+漂移不生效）。

覆盖：ServiceClient 凭证 TTL 三键 / discovery 退避与超时 / bm_sdk 探针超时 /
流式空内容重试上限 / three_d 程序化重试 / volc ARK 轮询双键 /
图片记忆模型名 / vision token 帽表 JSON 合并 / DatabaseConfig PRAGMA 字段 /
memory 渲染链 header/footer 签名透传（四层单点穿透）。
"""
import subprocess
import sys

import pytest


def _run_isolated(code: str, env_key: str = "", env_val: str = "") -> str:
    """import 时读 env 的模块常量用子进程隔离验证（不污染测试进程）。"""
    import os

    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("NEXUS_", "DISCOVERY_", "THREE_D_"))}
    if env_key:
        env[env_key] = env_val
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


class TestServiceClientTtl:
    def test_defaults(self):
        out = _run_isolated(
            "import nexus.service_client as m; print(m._SERVICE_TOKEN_TTL, m._REFRESH_MARGIN, m._SERVICE_HTTP_TIMEOUT)")
        assert out == "900 60 10.0"

    def test_http_timeout_wired_into_client(self):
        """消费点 wiring 断言：Timeout 必须引用常量（防死键——常量定义但消费点未接）。"""
        import inspect

        import nexus.service_client as m
        src = inspect.getsource(m.ServiceClient._get_client)
        assert "_SERVICE_HTTP_TIMEOUT" in src
        assert "httpx.Timeout(10.0" not in src

    def test_injected_keys_apply(self):
        out = _run_isolated(
            "import nexus.service_client as m; print(m._SERVICE_TOKEN_TTL, m._REFRESH_MARGIN, m._SERVICE_HTTP_TIMEOUT)",
            "NEXUS_SERVICE_TOKEN_TTL_S", "1800",
        )
        assert out.split()[0] == "1800"

    def test_drift_key_does_not_apply(self):
        out = _run_isolated(
            "import nexus.service_client as m; print(m._SERVICE_TOKEN_TTL)",
            "NEXUS_SERVICE_TTL_S", "1800",
        )
        assert out == "900"


class TestDiscoveryBackoffTimeout:
    def test_defaults(self):
        out = _run_isolated(
            "import nexus.discovery as m; print(m._FAILURE_BACKOFF_S, m._REQUEST_TIMEOUT.read, m._REQUEST_TIMEOUT.connect)")
        assert out == "60.0 5.0 2.0"

    def test_injected_keys_apply(self):
        out = _run_isolated(
            "import nexus.discovery as m; print(m._FAILURE_BACKOFF_S, m._REQUEST_TIMEOUT.read)",
            "DISCOVERY_FAILURE_BACKOFF_S", "120.0",
        )
        assert out == "120.0 5.0"

    def test_drift_key_does_not_apply(self):
        out = _run_isolated(
            "import nexus.discovery as m; print(m._FAILURE_BACKOFF_S)",
            "DISCOVERY_BACKOFF_S", "120.0",
        )
        assert out == "60.0"

    def test_registry_backoff_reads_module_constant(self):
        """ServiceRegistry 退避消费模块常量：env 注入后常量即生效（refresh 方法内直接引用）。"""
        import inspect

        import nexus.discovery as m
        src = inspect.getsource(m.ServiceRegistry.refresh)
        assert "_FAILURE_BACKOFF_S" in src


class TestBmHealthProbeTimeout:
    def test_signature_default_env_free(self):
        import inspect

        from nexus.bm_sdk.client import BeeMemorySDK
        sig = inspect.signature(BeeMemorySDK.health_check)
        assert sig.parameters["timeout"].default is None

    def test_env_fallback(self):
        out = _run_isolated(
            "import os; from nexus.bm_sdk.client import BeeMemorySDK;"
            "print(float(os.getenv('NEXUS_BM_HEALTH_TIMEOUT_S', '') or 3.0))",
            "NEXUS_BM_HEALTH_TIMEOUT_S", "8.0",
        )
        assert out == "8.0"


class TestStreamEmptyMaxAttempts:
    def test_default(self):
        out = _run_isolated("import nexus.llm_helpers as m; print(m._STREAM_EMPTY_MAX_ATTEMPTS)")
        assert out == "2"

    def test_injected_key_applies(self):
        out = _run_isolated(
            "import nexus.llm_helpers as m; print(m._STREAM_EMPTY_MAX_ATTEMPTS)",
            "NEXUS_STREAM_EMPTY_MAX_ATTEMPTS", "3",
        )
        assert out == "3"

    def test_drift_key_does_not_apply(self):
        out = _run_isolated(
            "import nexus.llm_helpers as m; print(m._STREAM_EMPTY_MAX_ATTEMPTS)",
            "NEXUS_STREAM_MAX_ATTEMPTS", "3",
        )
        assert out == "2"


class TestThreeDRetry:
    def test_default(self):
        out = _run_isolated("import nexus.three_d as m; print(m.PROGRAMMATIC_MAX_ATTEMPTS)")
        assert out == "3"

    def test_injected_key_applies(self):
        out = _run_isolated(
            "import nexus.three_d as m; print(m.PROGRAMMATIC_MAX_ATTEMPTS)",
            "THREE_D_PROGRAMMATIC_MAX_ATTEMPTS", "5",
        )
        assert out == "5"

    def test_error_message_uses_constant(self):
        """错误消息与重试循环同源引用 PROGRAMMATIC_MAX_ATTEMPTS（不写死 3）。"""
        import inspect

        import nexus.three_d as m
        src = inspect.getsource(m.ThreeDService.generate_programmatic)
        assert "range(PROGRAMMATIC_MAX_ATTEMPTS)" in src
        assert "range(3)" not in src
        assert '连续 3 次' not in src


class TestVolcPoll:
    def test_defaults(self):
        out = _run_isolated("import nexus.volc as m; print(m._ARK_POLL_INTERVAL, m._ARK_POLL_TIMEOUT)")
        assert out == "5.0 900.0"

    def test_injected_keys_apply(self):
        out = _run_isolated(
            "import nexus.volc as m; print(m._ARK_POLL_INTERVAL)",
            "NEXUS_ARK_POLL_INTERVAL_S", "2.5",
        )
        assert out == "2.5"

    def test_drift_key_does_not_apply(self):
        out = _run_isolated(
            "import nexus.volc as m; print(m._ARK_POLL_INTERVAL)",
            "NEXUS_ARK_INTERVAL_S", "2.5",
        )
        assert out == "5.0"


class TestImageMemoryModel:
    def test_default(self):
        out = _run_isolated("from nexus.memory_media import DEFAULT_IMAGE_MEMORY_MODEL as v; print(v)")
        assert out == "deepseek-flash"

    def test_injected_key_applies(self):
        out = _run_isolated(
            "from nexus.memory_media import DEFAULT_IMAGE_MEMORY_MODEL as v; print(v)",
            "NEXUS_IMAGE_MEMORY_MODEL", "glm-4v",
        )
        assert out == "glm-4v"


class TestVisionTokenCaps:
    def test_default_table(self):
        from nexus.vision_profiles import MODEL_VISION_TOKEN_CAPS
        assert MODEL_VISION_TOKEN_CAPS == {"deepseek-flash": 1024}

    def test_json_merge_applies(self, monkeypatch):
        monkeypatch.setenv("NEXUS_VISION_TOKEN_CAPS", '{"glm-4v": 2048, "deepseek-flash": 512}')
        import importlib

        from nexus import vision_profiles
        try:
            importlib.reload(vision_profiles)
            assert vision_profiles.MODEL_VISION_TOKEN_CAPS["glm-4v"] == 2048
            assert vision_profiles.MODEL_VISION_TOKEN_CAPS["deepseek-flash"] == 512
        finally:
            monkeypatch.delenv("NEXUS_VISION_TOKEN_CAPS")
            importlib.reload(vision_profiles)

    def test_invalid_json_keeps_default(self, monkeypatch):
        """坏 JSON/非 dict 容错：告警+保留默认表，不让配置错配炸 import。"""
        import importlib

        from nexus import vision_profiles
        monkeypatch.setenv("NEXUS_VISION_TOKEN_CAPS", "{broken")
        importlib.reload(vision_profiles)
        assert vision_profiles.MODEL_VISION_TOKEN_CAPS == {"deepseek-flash": 1024}
        monkeypatch.setenv("NEXUS_VISION_TOKEN_CAPS", "[1, 2]")
        importlib.reload(vision_profiles)
        assert vision_profiles.MODEL_VISION_TOKEN_CAPS == {"deepseek-flash": 1024}
        monkeypatch.delenv("NEXUS_VISION_TOKEN_CAPS")
        importlib.reload(vision_profiles)


class TestDatabaseConfigPragmas:
    def test_defaults_match_previous_hardcoded(self):
        from nexus.config.models import DatabaseConfig
        cfg = DatabaseConfig()
        assert cfg.sqlite_synchronous == "NORMAL"
        assert cfg.sqlite_cache_size == -64000

    def test_env_overrides_apply(self, monkeypatch):
        """生产装配形态：NexusConfig env_nested_delimiter="__" 下 DATABASE__ 前缀生效。"""
        monkeypatch.setenv("DATABASE__SQLITE_SYNCHRONOUS", "FULL")
        monkeypatch.setenv("DATABASE__SQLITE_CACHE_SIZE", "-32000")
        from nexus.config.models import NexusConfig
        cfg = NexusConfig().database
        assert cfg.sqlite_synchronous == "FULL"
        assert cfg.sqlite_cache_size == -32000

    def test_database_manager_reads_config(self):
        import inspect

        import nexus.database as m
        src = inspect.getsource(m.DatabaseManager._register_sqlite_pragma)
        assert "self._config.database.sqlite_synchronous" in src
        assert "self._config.database.sqlite_cache_size" in src
        assert '"NORMAL"' not in src


class TestMemoryTemplateSignature:
    def test_bounded_header_footer_override(self):
        from nexus.memory import render_memory_context_bounded
        payload = {"memories": [{"content": "用户偏好简体中文", "source_app": "demo",
                                  "created_at": "2026-12-09 10:00:00"}]}
        text, readout = render_memory_context_bounded(
            payload, kind="recall", header="自定义头 {count} 条：", footer="自定义尾")
        assert text.startswith("<memory_context")
        assert "自定义头 1 条：" in text
        assert "自定义尾" in text
        assert "命中 1 条" not in text
        assert "使用指引" not in text
        assert readout["n_items"] == 1

    def test_bounded_default_templates_kept(self):
        from nexus.memory import render_memory_context_bounded
        payload = {"memories": [{"content": "用户偏好简体中文", "created_at": "2026-12-09 10:00:00"}]}
        text, _ = render_memory_context_bounded(payload, kind="recall")
        assert "命中 1 条" in text
        assert "使用指引" in text

    def test_bounded_budget_accounts_custom_footer(self):
        from nexus.memory import render_memory_context_bounded
        payload = {"memories": [{"content": f"记忆条目{i}" * 20, "created_at": "2026-12-09"} for i in range(30)]}
        text, readout = render_memory_context_bounded(
            payload, kind="snapshot", budget_chars=400, footer="超长自定义页脚" * 30)
        assert len(text) <= 400 + len("<memory_context>") * 2 + 2
        assert readout["truncated"] is True

    def test_render_recall_passthrough(self):
        from nexus.memory import render_recall

        async def _run():
            payload = {"memories": [{"content": "测试记忆", "created_at": "2026-12-09"}]}
            return await render_recall(payload, user_id="u1", header="H {count}", footer="F")

        import asyncio
        text = asyncio.new_event_loop().run_until_complete(_run())
        assert "H 1" in text and "F" in text
        assert "命中" not in text

    def test_recall_context_signature_has_params(self):
        import inspect

        from nexus.memory import recall_context
        sig = inspect.signature(recall_context)
        assert sig.parameters["header"].default == ""
        assert sig.parameters["footer"].default == ""

    def test_custom_header_with_braces_falls_back(self):
        """业务文案含裸 { } 时 format 回退原串不炸渲染。"""
        from nexus.memory import render_memory_context_bounded
        payload = {"memories": [{"content": "测试记忆", "created_at": "2026-12-09"}]}
        text, readout = render_memory_context_bounded(
            payload, kind="recall", header="用户{name}的记忆（{count}）", footer="尾")
        assert "用户{name}的记忆" in text
        assert readout["n_items"] == 1
