"""Lion 配置中心集成：聊天/向量/图像等 LLM 配置读取与缓存。"""
from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING, Optional

from nexus.config import NexusConfig, get_settings
from nexus.lion_watch import LionWatcher
from nexus.logging import get_logger

if TYPE_CHECKING:
    from nexus.lion_sdk import LionSDK

logger = get_logger("nexus.lion")

_lion_instance: Optional["LionIntegration"] = None


class LionConfigError(RuntimeError):
    """Lion 配置拉取失败（不可达/鉴权失败/SDK 缺失）。禁止静默降级掩盖问题。"""

# 配置缓存 TTL（历史 P0 调参 300s → 60s 的写死面已透出 env；改后重启生效）
_CACHE_TTL: int = int(os.environ.get("NEXUS_LION_CACHE_TTL_S", "60"))
_USAGE_FLUSH_INTERVAL: float = 300.0

_DYNAMIC_GATEWAY_KEYS: tuple[str, ...] = ("chat", "chat.air", "chat.advanced", "websearch")


async def _resolve_chat_gateway_base(config: dict[str, object]) -> dict[str, object]:
    """LLM 网关地址动态解析（台账优先）：nexus.discovery 按 miniDeploy 注册表实动端口解析，
    不可用回退 env PM_GATEWAY_URL，再回退 Lion 静态；永不 raise。端口漂移随台账自动跟随。"""
    if not config:
        return config
    gateway = ""
    try:
        from nexus.discovery import resolve_service
        base = await resolve_service("promptmanager")
        if base:
            gateway = str(base).rstrip("/") + "/api/gateway/v1"
    except Exception:
        gateway = ""
    if not gateway:
        env = str(os.environ.get("PM_GATEWAY_URL") or "").strip()
        if env and not env.startswith("${") and env.startswith("http"):
            gateway = env
    if not gateway:
        return config
    merged = dict(config)
    merged["base_url"] = gateway
    return merged


class _ReentrantAsyncLock:
    """同任务可重入的异步锁。

    Lion 配置解析会嵌套：get_business_config 持锁期间经 ServiceClient 解析
    UC 凭证，后者又回读 get_infra_config。asyncio.Lock 不可重入，同任务
    二次 acquire 会永久挂起；这里允许同任务重入，跨任务仍互斥。
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._owner: Optional[asyncio.Task] = None
        self._depth: int = 0

    async def __aenter__(self) -> "_ReentrantAsyncLock":
        task = asyncio.current_task()
        if self._owner is task and task is not None:
            self._depth += 1
            return self
        await self._lock.acquire()
        self._owner = task
        self._depth = 1
        return self

    async def __aexit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[object],
    ) -> None:
        self._depth -= 1
        if self._depth <= 0:
            self._owner = None
            self._depth = 0
            self._lock.release()


class LionIntegration:
    def __init__(self, config: Optional[NexusConfig] = None) -> None:
        self._config: NexusConfig = config or get_settings()
        self._cache: dict[str, dict[str, object]] = {}
        self._cache_ts: dict[str, float] = {}
        self._last_good: dict[str, dict[str, object]] = {}
        self._lock: "_ReentrantAsyncLock" = _ReentrantAsyncLock()
        self._lion_sdk: Optional["LionSDK"] = None
        self._usage: dict[str, int] = {}
        self._usage_task: Optional[asyncio.Task[None]] = None
        self._watcher: Optional[LionWatcher] = None

    def _get_lion_sdk(self) -> "LionSDK":
        """惰性创建共享 LionSDK：连接池跨 fetch 复用，避免每次拉配置重建 TCP 连接。"""
        if self._lion_sdk is None:
            from nexus.lion_sdk import LionSDK

            lion_cfg = self._config.lion
            self._lion_sdk = LionSDK(
                base_url=lion_cfg.base_url,
                namespace=lion_cfg.namespace,
                fallback_namespace="default",
                # LION_SERVICE_TOKEN 缺位退 SERVICE_TOKEN（同值单源）：UC 短效 JWT
                # 对 Lion service auth 无效（401→信封降级 unknown error），配置拉取
                # 整链灭（r28 PiYing 供应链断链实锤）。
                service_token=os.getenv("LION_SERVICE_TOKEN") or os.getenv("SERVICE_TOKEN") or None,
            )
        return self._lion_sdk

    async def aclose(self) -> None:
        """关闭共享连接池（应用 shutdown 时调用）；下次 fetch 自动重建。"""
        if self._watcher is not None:
            await self._watcher.stop()
            self._watcher = None
        if self._usage_task is not None:
            self._usage_task.cancel()
            self._usage_task = None
        if self._lion_sdk is not None:
            await self._lion_sdk.close()
            self._lion_sdk = None

    def _ensure_watch(self) -> None:
        """惰性启动 SSE 变更监听（默认开，NEXUS_LION_WATCH=0 关闭）；失败退化 TTL。"""
        if self._watcher is not None:
            return
        if os.getenv("NEXUS_LION_WATCH", "1").lower() in ("0", "false", "off", "no"):
            return
        try:
            lion_cfg = self._config.lion
            token = os.getenv("LION_SERVICE_TOKEN") or os.getenv("SERVICE_TOKEN") or ""
            namespaces = [lion_cfg.namespace]
            if "default" not in namespaces:
                namespaces.append("default")
            self._watcher = LionWatcher(
                lion_cfg.base_url, namespaces, token, self._invalidate_cache
            )
            self._watcher.start()
        except Exception as exc:
            logger.warning("Lion watch 启动失败，退化为 TTL 轮询: %s", exc)
            self._watcher = None

    def _invalidate_cache(self) -> None:
        """变更命中即清空本地缓存快照与类型化业务配置状态（保留 last_good 供回源失败降级）。"""
        self._cache.clear()
        self._cache_ts.clear()
        try:
            from nexus import config_spec

            config_spec.reset_business_config_state()
        except Exception:
            pass
        logger.debug("Lion watch 变更，已清空本地配置缓存与 BusinessConfig 状态")

    def _record_usage(self, key: str) -> None:
        self._usage[key] = self._usage.get(key, 0) + 1
        if self._usage_task is None or self._usage_task.done():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._usage_task = loop.create_task(self._usage_loop())

    async def _usage_loop(self) -> None:
        while True:
            await asyncio.sleep(_USAGE_FLUSH_INTERVAL)
            await self._flush_usage()

    async def _flush_usage(self) -> None:
        if not self._usage:
            return
        items = [
            {
                "namespace": self._config.lion.namespace,
                "group_name": "business",
                "key": key,
                "count": count,
            }
            for key, count in self._usage.items()
        ]
        self._usage = {}
        try:
            await self._get_lion_sdk()._request(
                "/api/v1/registry/usage", method="POST", data={"items": items}
            )
        except Exception as exc:
            logger.debug("Lion config usage report skipped: %s", exc)

    async def get_config(
        self,
        key: str,
        prefer_gateway: bool = True,
        use_cache: bool = True,
    ) -> dict[str, object]:
        self._ensure_watch()
        if use_cache and self._is_cache_valid(key):
            return self._cache[key]

        async with self._lock:
            if use_cache and self._is_cache_valid(key):
                return self._cache[key]

            config: dict[str, object] = await self._fetch_config(key, prefer_gateway)
            if config:
                self._cache[key] = config
                self._cache_ts[key] = time.monotonic()
            return config

    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache or key not in self._cache_ts:
            return False
        return (time.monotonic() - self._cache_ts[key]) < _CACHE_TTL

    async def _fetch_config(
        self,
        key: str,
        prefer_gateway: bool,
    ) -> dict[str, object]:
        lion_cfg = self._config.lion
        try:
            result = await self._get_lion_sdk().get_ready_config(
                key, prefer_gateway=prefer_gateway
            )
        except ImportError as exc:
            raise LionConfigError(
                f"lion_sdk 未安装，无法从 Lion 读取配置（key={key}），拒绝静默降级"
            ) from exc
        except Exception as exc:
            raise LionConfigError(
                f"Lion 配置拉取异常: key={key}, namespace={lion_cfg.namespace}, "
                f"base_url={lion_cfg.base_url}: {exc}"
            ) from exc
        if result.get("success") is False:
            detail = str(result.get("detail", "unknown error"))
            if detail.startswith("Config not found"):
                return {}
            raise LionConfigError(
                f"Lion 配置拉取失败: key={key}, namespace={lion_cfg.namespace}, "
                f"base_url={lion_cfg.base_url}: {detail}"
            )
        if prefer_gateway and key in _DYNAMIC_GATEWAY_KEYS:
            result = await _resolve_chat_gateway_base(result)
        return result

    async def get_infra_config(self, key: str, use_cache: bool = True) -> dict[str, object]:
        self._ensure_watch()
        if use_cache and self._is_cache_valid(key):
            return self._cache[key]

        async with self._lock:
            if use_cache and self._is_cache_valid(key):
                return self._cache[key]

            config: dict[str, object] = await self._fetch_infra_config(key)
            if config and config.get("success") is not False:
                self._cache[key] = config
                self._cache_ts[key] = time.monotonic()
                self._last_good[key] = config
            elif key in self._last_good:
                logger.warning("Lion infra config serving last-good (key=%s)", key)
                return self._last_good[key]
            return config

    async def _fetch_infra_config(self, key: str) -> dict[str, object]:
        try:
            config = await self._get_lion_sdk().get_infra_config(key)
        except ImportError:
            logger.warning("lion_sdk not installed, Lion integration disabled")
            return {}
        except Exception as exc:
            logger.error("Lion infra config fetch failed (key=%s): %s", key, str(exc))
            return {}
        if config.get("success") is False:
            logger.warning(
                "Lion infra config fetch failed (key=%s): %s",
                key, config.get("detail", "unknown"),
            )
        return config

    def get_business_config_sync(self, key: str) -> dict[str, object]:
        """同步读业务配置：只读已缓存的值，不发起网络 IO（缓存未热返回空 dict）。

        供同步上下文（如限流器初始化）消费 lion 配置；缓存填充仍由异步
        get_business_config 负责。
        """
        cache_key = f"business::{key}"
        if self._is_cache_valid(cache_key):
            self._record_usage(key)
            return self._cache[cache_key]
        return self._last_good.get(cache_key, {})

    async def get_business_config(self, key: str, use_cache: bool = True) -> dict[str, object]:
        self._ensure_watch()
        cache_key = f"business::{key}"
        if use_cache and self._is_cache_valid(cache_key):
            self._record_usage(key)
            return self._cache[cache_key]

        async with self._lock:
            if use_cache and self._is_cache_valid(cache_key):
                self._record_usage(key)
                return self._cache[cache_key]

            config: dict[str, object] = await self._fetch_business_config(key)
            if config and config.get("success") is not False:
                self._cache[cache_key] = config
                self._cache_ts[cache_key] = time.monotonic()
                self._last_good[cache_key] = config
                self._record_usage(key)
            elif cache_key in self._last_good:
                logger.warning("Lion business config serving last-good (key=%s)", key)
                self._record_usage(key)
                return self._last_good[cache_key]
            return config

    async def _fetch_business_config(self, key: str) -> dict[str, object]:
        try:
            config = await self._get_lion_sdk().get_business_config(key)
        except ImportError:
            logger.warning("lion_sdk not installed, Lion integration disabled")
            return {}
        except Exception as exc:
            logger.error("Lion business config fetch failed (key=%s): %s", key, str(exc))
            return {}
        if config.get("success") is False:
            logger.warning(
                "Lion business config fetch failed (key=%s): %s",
                key, config.get("detail", "unknown"),
            )
        return config

    async def get_chat_config(self, prefer_gateway: bool = True) -> dict[str, object]:
        return await self.get_config("chat", prefer_gateway=prefer_gateway)

    async def get_embed_config(self, prefer_gateway: bool = True) -> dict[str, object]:
        return await self.get_config("embed", prefer_gateway=prefer_gateway)

    async def get_image_config(self, prefer_gateway: bool = True) -> dict[str, object]:
        return await self.get_config("image", prefer_gateway=prefer_gateway)

    def clear_cache(self) -> None:
        self._cache.clear()
        self._cache_ts.clear()

def get_lion() -> LionIntegration:
    global _lion_instance
    if _lion_instance is None:
        _lion_instance = LionIntegration()
    return _lion_instance


async def get_chat_config(prefer_gateway: bool = True) -> dict[str, object]:
    return await get_lion().get_chat_config(prefer_gateway=prefer_gateway)


async def get_embed_config(prefer_gateway: bool = True) -> dict[str, object]:
    return await get_lion().get_embed_config(prefer_gateway=prefer_gateway)


async def get_image_config(prefer_gateway: bool = True) -> dict[str, object]:
    return await get_lion().get_image_config(prefer_gateway=prefer_gateway)


async def get_infra_config(key: str, use_cache: bool = True) -> dict[str, object]:
    return await get_lion().get_infra_config(key, use_cache=use_cache)


async def get_business_config(key: str, use_cache: bool = True) -> dict[str, object]:
    return await get_lion().get_business_config(key, use_cache=use_cache)


def clear_lion_cache() -> None:
    get_lion().clear_cache()
