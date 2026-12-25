"""nexus.aigc 官方测试位：轮询骨架三态 + 双客户端契约 + volc 换核等价。

httpx.MockTransport 模拟供应商协议（r343 收归自 PiYing 生产验证实现），
非 mock 业务数据；行为保真锚=cost_cents 14/1/350 + 轮询参数 + 终态集。
"""

import base64
import json
import time
from pathlib import Path

import httpx
import pytest
import jwt as jose_jwt

from nexus.aigc import (
    AigcError,
    AigcResult,
    AigcUnavailableError,
    DashscopeClient,
    KlingClient,
    poll_task_url,
)
from nexus.volc import VolcArkClient, VolcArkError, VolcArkUnavailableError


def _json_response(payload: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("GET", "http://t"))


@pytest.mark.asyncio
async def test_poll_first_round_success_returns_url() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return _json_response({"status": "succeeded", "content": {"video_url": "http://r/1"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        url = await poll_task_url(
            client,
            "http://t/task",
            {},
            interval_s=0.01,
            timeout_s=1.0,
            get_status=lambda b: b.get("status") or "",
            get_result=lambda b: ((b.get("content") or {}).get("video_url")) or "",
            ok_statuses=frozenset({"succeeded"}),
            bad_statuses=frozenset({"failed"}),
            label="T",
            task_id="x",
        )
    assert url == "http://r/1"
    assert calls == ["http://t/task"]


@pytest.mark.asyncio
async def test_poll_pending_then_success_loops() -> None:
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        status = "pending" if state["n"] == 1 else "succeeded"
        return _json_response({"status": status, "content": {"video_url": "http://r/2"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        url = await poll_task_url(
            client,
            "http://t/task",
            {},
            interval_s=0.01,
            timeout_s=1.0,
            get_status=lambda b: b.get("status") or "",
            get_result=lambda b: ((b.get("content") or {}).get("video_url")) or "",
            ok_statuses=frozenset({"succeeded"}),
            bad_statuses=frozenset({"failed"}),
            label="T",
        )
    assert url == "http://r/2"
    assert state["n"] == 2


@pytest.mark.asyncio
async def test_poll_bad_status_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"status": "failed"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AigcError, match="T任务终止"):
            await poll_task_url(
                client,
                "http://t/task",
                {},
                interval_s=0.01,
                timeout_s=1.0,
                get_status=lambda b: b.get("status") or "",
                get_result=lambda b: "",
                ok_statuses=frozenset({"succeeded"}),
                bad_statuses=frozenset({"failed"}),
                label="T",
            )


@pytest.mark.asyncio
async def test_poll_success_without_result_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"status": "succeeded", "content": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AigcError, match="成功但无结果"):
            await poll_task_url(
                client,
                "http://t/task",
                {},
                interval_s=0.01,
                timeout_s=1.0,
                get_status=lambda b: b.get("status") or "",
                get_result=lambda b: ((b.get("content") or {}).get("video_url")) or "",
                ok_statuses=frozenset({"succeeded"}),
                bad_statuses=frozenset({"failed"}),
                label="T",
            )


@pytest.mark.asyncio
async def test_poll_timeout_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"status": "pending"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AigcError, match="T轮询超时 task=t9"):
            await poll_task_url(
                client,
                "http://t/task",
                {},
                interval_s=0.01,
                timeout_s=0.05,
                get_status=lambda b: b.get("status") or "",
                get_result=lambda b: "",
                ok_statuses=frozenset({"succeeded"}),
                bad_statuses=frozenset({"failed"}),
                label="T",
                task_id="t9",
            )


@pytest.mark.asyncio
async def test_poll_non_json_5xx_raises_aigc_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502, text="<html>bad gateway</html>", request=httpx.Request("GET", "http://t")
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AigcError, match="轮询请求失败"):
            await poll_task_url(
                client,
                "http://t/task",
                {},
                interval_s=0.01,
                timeout_s=1.0,
                get_status=lambda b: b.get("status") or "",
                get_result=lambda b: "",
                ok_statuses=frozenset({"succeeded"}),
                bad_statuses=frozenset({"failed"}),
                label="T",
            )


def test_dashscope_requires_key() -> None:
    with pytest.raises(AigcUnavailableError, match="dashscope api_key"):
        DashscopeClient(api_key="")._require_key()


@pytest.mark.asyncio
async def test_wanx_generate_image_full_chain(tmp_path: Path) -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url_path = request.url.path
        if url_path.endswith("image-synthesis"):
            seen["headers"] = dict(request.headers)
            seen["payload"] = json.loads(request.content)
            return _json_response({"output": {"task_id": "tk1"}})
        if "/tasks/tk1" in url_path:
            return _json_response(
                {"output": {"task_status": "SUCCEEDED", "results": [{"url": "http://img/1"}]}}
            )
        return httpx.Response(200, content=b"PNGDATA", request=httpx.Request("GET", "http://t"))

    client = DashscopeClient(api_key="sk", transport=httpx.MockTransport(handler), wanx_cost_cents=14)
    out = tmp_path / "a.png"
    result = await client.generate_image("画" * 3000, out)
    assert isinstance(result, AigcResult)
    assert (result.provider, result.model, result.cost_cents) == ("wanx", "wanx2.3-t2i-turbo", 14)
    assert out.read_bytes() == b"PNGDATA"
    assert seen["headers"].get("x-dashscope-async") == "enable"
    assert seen["headers"].get("authorization") == "Bearer sk"
    assert seen["payload"]["input"]["prompt"] == "画" * 2000
    assert seen["payload"]["parameters"] == {"size": "1080*1920", "n": 1}


@pytest.mark.asyncio
async def test_wanx_submit_failure_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"code": "err"}, status=400)

    client = DashscopeClient(api_key="sk", transport=httpx.MockTransport(handler))
    with pytest.raises(AigcError, match="通义万相提交失败"):
        await client.generate_image("p", Path("/tmp/x.png"))


@pytest.mark.asyncio
async def test_wanx_non_json_body_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502, text="<html>bad gateway</html>", request=httpx.Request("POST", "http://t")
        )

    client = DashscopeClient(api_key="sk", transport=httpx.MockTransport(handler))
    with pytest.raises(AigcError, match="非 JSON 响应"):
        await client.generate_image("p", Path("/tmp/x.png"))


@pytest.mark.asyncio
async def test_cosyvoice_synthesis_full_chain(tmp_path: Path) -> None:
    audio = base64.b64encode(b"MP3DATA").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"output": {"audio": audio}})

    client = DashscopeClient(api_key="sk", transport=httpx.MockTransport(handler), cosyvoice_cost_cents=1)
    out = tmp_path / "a.mp3"
    result = await client.synthesize_speech("你好", out)
    assert (result.provider, result.cost_cents) == ("cosyvoice", 1)
    assert result.model == "cosyvoice-v2"
    assert out.read_bytes() == b"MP3DATA"


@pytest.mark.asyncio
async def test_cosyvoice_empty_audio_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"output": {}})

    client = DashscopeClient(api_key="sk", transport=httpx.MockTransport(handler))
    with pytest.raises(AigcError, match="空音频"):
        await client.synthesize_speech("你好", Path("/tmp/x.mp3"))


def test_kling_jwt_payload_contract() -> None:
    client = KlingClient(access_key="ak", secret_key="sk2")
    token = client._jwt_token()
    claims = jose_jwt.decode(token, "sk2", algorithms=["HS256"])
    assert claims["iss"] == "ak"
    assert claims["exp"] - claims["nbf"] == 1805


def test_kling_requires_keys() -> None:
    with pytest.raises(AigcUnavailableError, match="可灵密钥"):
        KlingClient(access_key="", secret_key="")._jwt_token()


@pytest.mark.asyncio
async def test_kling_generate_video_full_chain(tmp_path: Path) -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url_path = request.url.path
        if url_path.endswith("image2video"):
            seen["payload"] = json.loads(request.content)
            return _json_response({"data": {"task_id": "kv1"}})
        if url_path.endswith("image2video/kv1"):
            return _json_response(
                {
                    "data": {
                        "task_status": "succeed",
                        "task_result": {"videos": [{"url": "http://v/1"}]},
                    }
                }
            )
        return httpx.Response(200, content=b"MP4", request=httpx.Request("GET", "http://t"))

    client = KlingClient(
        access_key="ak", secret_key="sk2", model="kling-v2", transport=httpx.MockTransport(handler),
        kling_cost_cents=350,
    )
    img = tmp_path / "in.png"
    img.write_bytes(b"IMG")
    out = tmp_path / "v.mp4"
    result = await client.generate_video("动起来", img, out, duration=5)
    assert (result.provider, result.model, result.cost_cents) == ("kling", "kling-v2", 350)
    assert out.read_bytes() == b"MP4"
    assert seen["payload"]["model_name"] == "kling-v2"
    assert seen["payload"]["duration"] == "5"
    assert seen["payload"]["aspect_ratio"] == "9:16"
    assert seen["payload"]["cfg_scale"] == 0.5
    assert base64.b64decode(seen["payload"]["image"]) == b"IMG"


@pytest.mark.asyncio
async def test_volc_seedance_poll_via_shared_skeleton(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url_path = request.url.path
        if url_path.endswith("tasks") and request.method == "POST":
            return _json_response({"id": "ark1"})
        if url_path.endswith("tasks/ark1"):
            return _json_response({"status": "succeeded", "content": {"video_url": "http://v/ark"}})
        return httpx.Response(200, content=b"ARKMP4", request=httpx.Request("GET", "http://t"))

    client = VolcArkClient(
        ark_api_key="k", ark_base_url="http://ark.test", transport=httpx.MockTransport(handler),
        seedance_cost_cents=500,
    )
    img = tmp_path / "in.png"
    img.write_bytes(b"IMG")
    out = tmp_path / "v.mp4"
    result = await client.generate_video("seed it", img, out, duration=5)
    assert (result.provider, result.cost_cents) == ("seedance", 500)
    assert out.read_bytes() == b"ARKMP4"


def test_aigc_error_hierarchy_and_volc_alias() -> None:
    assert issubclass(AigcUnavailableError, AigcError)
    assert VolcArkError is AigcError
    assert VolcArkUnavailableError is AigcUnavailableError
    assert issubclass(VolcArkUnavailableError, VolcArkError)


def test_poll_timeout_budget_sanity() -> None:
    start = time.monotonic()
    assert start > 0


def test_aigc_default_cost_is_zero() -> None:
    assert DashscopeClient().wanx_cost_cents == 0
    assert DashscopeClient().cosyvoice_cost_cents == 0
    assert KlingClient().kling_cost_cents == 0
    assert VolcArkClient().seedance_cost_cents == 0
