"""AIGC 异步任务式供应商客户端：通义万相生图 + CosyVoice TTS + 可灵视频。

轮询骨架 poll_task_url 单源（nexus.volc._poll_ark_task / PiYing wanx / kling
三副本收敛，r343）。异常类 AigcError/AigcUnavailableError 为 AIGC 供应商
通用失败/未配置语义（火山面经 nexus.volc 别名 VolcArkError 兼容）；成本单价
经构造参数注入（默认值 _DEFAULT_*_COST_CENTS 为舰队基准价，非对应租户须显式
覆盖自家价格），本模块不读任何环境变量。
"""

from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import jwt

_PROMPT_CAP = 2000
_DEFAULT_WANX_COST_CENTS = 14
_DEFAULT_COSYVOICE_COST_CENTS = 1
_DEFAULT_KLING_COST_CENTS = 350
_WANX_POLL_INTERVAL_S = 4.0
_WANX_POLL_TIMEOUT_S = 600.0
_KLING_POLL_INTERVAL_S = 6.0
_KLING_POLL_TIMEOUT_S = 900.0


class AigcError(Exception):
    """AIGC 供应商调用失败（提交/轮询/下载任一环）。"""


class AigcUnavailableError(AigcError):
    """供应商凭证未配置——调用方应跳过而非重试（断路器 excluded 面）。"""


@dataclass
class AigcResult:
    provider: str
    model: str
    cost_cents: int = 0
    meta: dict = field(default_factory=dict)


async def poll_task_url(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    *,
    interval_s: float,
    timeout_s: float,
    get_status: Callable[[dict], str],
    get_result: Callable[[dict], str],
    ok_statuses: frozenset[str],
    bad_statuses: frozenset[str],
    label: str,
    task_id: str = "",
) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        detail = await client.get(url, headers=headers)
        try:
            detail.raise_for_status()
            body = detail.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AigcError(f"{label}轮询请求失败: {type(exc).__name__}") from exc
        status = get_status(body)
        if status in ok_statuses:
            result = get_result(body)
            if not result:
                raise AigcError(f"{label}成功但无结果: {body}")
            return result
        if status in bad_statuses:
            raise AigcError(f"{label}任务终止: {body}")
        await asyncio.sleep(interval_s)
    raise AigcError(f"{label}轮询超时 task={task_id}")


class DashscopeClient:
    """通义万相文生图（异步任务）+ CosyVoice 语音合成。参数全部构造注入。"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://dashscope.aliyuncs.com",
        wanx_model: str = "wanx2.3-t2i-turbo",
        cosyvoice_model: str = "cosyvoice-v2",
        cosyvoice_voice: str = "longxiaochun",
        transport: httpx.AsyncBaseTransport | None = None,
        wanx_cost_cents: int = _DEFAULT_WANX_COST_CENTS,
        cosyvoice_cost_cents: int = _DEFAULT_COSYVOICE_COST_CENTS,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.wanx_model = wanx_model
        self.cosyvoice_model = cosyvoice_model
        self.cosyvoice_voice = cosyvoice_voice
        self._transport = transport
        self.wanx_cost_cents = wanx_cost_cents
        self.cosyvoice_cost_cents = cosyvoice_cost_cents

    def _require_key(self) -> str:
        if not self.api_key:
            raise AigcUnavailableError(
                "dashscope api_key 未配置（Lion assets_providers 或 env DASHSCOPE_API_KEY）"
            )
        return self.api_key

    async def generate_image(self, prompt: str, out_path: Path) -> AigcResult:
        api_key = self._require_key()
        headers = {"Authorization": f"Bearer {api_key}", "X-DashScope-Async": "enable"}
        payload = {
            "model": self.wanx_model,
            "input": {"prompt": prompt[:_PROMPT_CAP]},
            "parameters": {"size": "1080*1920", "n": 1},
        }
        async with httpx.AsyncClient(timeout=60.0, transport=self._transport) as client:
            submit = await client.post(
                f"{self.base_url}/api/v1/services/aigc/text2image/image-synthesis",
                headers=headers,
                json=payload,
            )
            body = _json_body(submit, "通义万相提交失败")
            task_id = (body.get("output") or {}).get("task_id") or ""
            if not task_id:
                raise AigcError("通义万相无任务 id")
            url = await poll_task_url(
                client,
                f"{self.base_url}/api/v1/tasks/{task_id}",
                {"Authorization": f"Bearer {api_key}"},
                interval_s=_WANX_POLL_INTERVAL_S,
                timeout_s=_WANX_POLL_TIMEOUT_S,
                get_status=lambda b: (b.get("output") or {}).get("task_status") or "",
                get_result=_wanx_result_url,
                ok_statuses=frozenset({"SUCCEEDED"}),
                bad_statuses=frozenset({"FAILED", "CANCELED", "UNKNOWN"}),
                label="通义万相",
                task_id=task_id,
            )
            downloaded = await client.get(url)
            try:
                downloaded.raise_for_status()
            except httpx.HTTPError as exc:
                raise AigcError(f"通义万相结果下载失败: {type(exc).__name__}") from exc
            await asyncio.to_thread(out_path.write_bytes, downloaded.content)
        return AigcResult(provider="wanx", model=self.wanx_model, cost_cents=self.wanx_cost_cents)

    async def synthesize_speech(self, text: str, out_path: Path) -> AigcResult:
        api_key = self._require_key()
        payload = {
            "model": self.cosyvoice_model,
            "input": {"text": text[:_PROMPT_CAP], "voice": self.cosyvoice_voice},
        }
        async with httpx.AsyncClient(timeout=120.0, transport=self._transport) as client:
            response = await client.post(
                f"{self.base_url}/api/v1/services/aigc/text2audio/generation",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
            body = _json_body(response, "CosyVoice 失败")
            audio_b64 = ((body.get("output") or {}).get("audio")) or ""
            if not audio_b64:
                raise AigcError("CosyVoice 返回空音频")
            await asyncio.to_thread(out_path.write_bytes, base64.b64decode(audio_b64))
        return AigcResult(provider="cosyvoice", model=self.cosyvoice_model, cost_cents=self.cosyvoice_cost_cents)


class KlingClient:
    """可灵图生视频（JWT HS256 鉴权 + 异步任务轮询）。参数全部构造注入。"""

    def __init__(
        self,
        access_key: str = "",
        secret_key: str = "",
        base_url: str = "https://api.klingai.com",
        model: str = "kling-v1",
        mode: str = "std",
        transport: httpx.AsyncBaseTransport | None = None,
        kling_cost_cents: int = _DEFAULT_KLING_COST_CENTS,
    ) -> None:
        self.access_key = access_key
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.mode = mode
        self._transport = transport
        self.kling_cost_cents = kling_cost_cents

    def _jwt_token(self) -> str:
        if not self.access_key or not self.secret_key:
            raise AigcUnavailableError(
                "可灵密钥未配置（Lion assets_providers 或 env KLING_ACCESS_KEY/SECRET_KEY）"
            )
        now = int(time.time())
        return jwt.encode(
            {"iss": self.access_key, "exp": now + 1800, "nbf": now - 5},
            self.secret_key,
            algorithm="HS256",
            headers={"alg": "HS256"},
        )

    async def generate_video(
        self, prompt: str, image_path: Path, out_path: Path, duration: int = 5
    ) -> AigcResult:
        headers = {"Authorization": f"Bearer {self._jwt_token()}"}
        image_b64 = await asyncio.to_thread(_b64_data, image_path)
        payload = {
            "model_name": self.model,
            "mode": self.mode,
            "image": image_b64,
            "prompt": prompt[:_PROMPT_CAP],
            "duration": str(duration),
            "aspect_ratio": "9:16",
            "cfg_scale": 0.5,
        }
        async with httpx.AsyncClient(timeout=60.0, transport=self._transport) as client:
            submit = await client.post(
                f"{self.base_url}/v1/videos/image2video",
                headers=headers,
                json=payload,
            )
            body = _json_body(submit, "可灵提交失败")
            task_id = ((body.get("data") or {}).get("task_id")) or ""
            if not task_id:
                raise AigcError("可灵无任务 id")
            url = await poll_task_url(
                client,
                f"{self.base_url}/v1/videos/image2video/{task_id}",
                headers,
                interval_s=_KLING_POLL_INTERVAL_S,
                timeout_s=_KLING_POLL_TIMEOUT_S,
                get_status=lambda b: ((b.get("data") or {}).get("task_status")) or "",
                get_result=_kling_result_url,
                ok_statuses=frozenset({"succeed"}),
                bad_statuses=frozenset({"failed", "unknown"}),
                label="可灵",
                task_id=task_id,
            )
            downloaded = await client.get(url)
            try:
                downloaded.raise_for_status()
            except httpx.HTTPError as exc:
                raise AigcError(f"可灵结果下载失败: {type(exc).__name__}") from exc
            await asyncio.to_thread(out_path.write_bytes, downloaded.content)
        return AigcResult(provider="kling", model=self.model, cost_cents=self.kling_cost_cents)


def _wanx_result_url(body: dict) -> str:
    results = (body.get("output") or {}).get("results") or []
    if not results:
        return ""
    return ((results[0] or {}).get("url")) or ""


def _kling_result_url(body: dict) -> str:
    videos = (((body.get("data") or {}).get("task_result") or {}).get("videos")) or []
    if not videos:
        return ""
    return ((videos[0] or {}).get("url")) or ""


def _b64_data(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


def _json_body(response: httpx.Response, error_label: str) -> dict:
    try:
        body = response.json()
    except ValueError as exc:
        raise AigcError(f"{error_label}: 非 JSON 响应 status={response.status_code}") from exc
    if response.status_code != 200:
        raise AigcError(f"{error_label}: {body}")
    return body


__all__ = [
    "AigcError",
    "AigcResult",
    "AigcUnavailableError",
    "DashscopeClient",
    "KlingClient",
    "poll_task_url",
]
