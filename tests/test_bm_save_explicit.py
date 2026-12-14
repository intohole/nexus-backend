"""bm_sdk save_explicit_memory 守底（S295）：显式记忆通道 /me/memories 直打契约。

与 add_memory（/add agent 轨）分轨：tags 原生落库+deduped 回执+user_id Query 委托；
响应形态 APIResponse {code,message,data}（判 code==200）。
"""
import pytest

from nexus.bm_sdk import BeeMemorySDK, get_bm_sdk


@pytest.fixture()
def capture(monkeypatch):
    calls: list[dict] = []

    async def fake_request(self, method, endpoint, data=None, params=None):
        calls.append({"method": method, "endpoint": endpoint, "data": data, "params": params})
        return {"code": 200, "message": "Memory saved", "data": {"memory_id": 7, "deduped": None}}

    monkeypatch.setattr(BeeMemorySDK, "_request", fake_request)
    return calls


@pytest.mark.anyio
async def test_save_explicit_memory_wire_contract(capture):
    sdk = BeeMemorySDK(app_name="default")
    await sdk.save_explicit_memory(content="线索A", user_id="u1", app_name="xunji", tags=["clue"])
    call = capture[0]
    assert call["method"] == "POST"
    assert call["endpoint"] == "/api/memory/v1/me/memories"
    assert call["data"]["content"] == "线索A"
    assert call["data"]["app_name"] == "xunji"
    assert call["data"]["tags"] == ["clue"]
    assert call["params"]["user_id"] == "u1"


@pytest.mark.anyio
async def test_save_explicit_memory_tags_omitted_when_none(capture):
    sdk = BeeMemorySDK(app_name="default")
    await sdk.save_explicit_memory(content="m", user_id="u2")
    assert "tags" not in capture[0]["data"]


@pytest.mark.anyio
async def test_save_explicit_memory_app_name_fallback(capture):
    sdk = BeeMemorySDK(app_name="myapp")
    await sdk.save_explicit_memory(content="m", user_id="u3", tags=None)
    assert capture[0]["data"]["app_name"] == "myapp"


@pytest.mark.anyio
async def test_save_explicit_memory_returns_api_response_envelope(capture):
    sdk = BeeMemorySDK(app_name="default")
    result = await sdk.save_explicit_memory(content="m", user_id="u4", tags=["clue"])
    assert result["code"] == 200
    assert result["data"]["memory_id"] == 7


def test_get_bm_sdk_singleton_shape():
    sdk = get_bm_sdk(app_name="default")
    assert hasattr(sdk, "save_explicit_memory")
