"""Lion SDK 契约测试：401 detail 信封不吞真因 + 跨 loop 复用自愈重建。"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from nexus.lion_sdk import LionSDK
from nexus.sdk_base import BaseAsyncClient


def _sdk_with_response(status_code: int, payload: dict) -> LionSDK:
    sdk = LionSDK(base_url="http://lion-test", service_token="t")
    request = httpx.Request(
        "GET", "http://lion-test/api/v1/namespaces/default/configs/llm/chat"
    )

    class _FakeClient:
        async def request(self, method, url, headers=None, **kwargs):
            return httpx.Response(status_code, json=payload, request=request)

    async def _get_client():
        return _FakeClient()

    sdk._get_client = _get_client
    return sdk


@pytest.mark.asyncio
async def test_401_fastapi_detail_envelope_not_swallowed():
    """401 走 FastAPI 默认信封 {"detail":...}（无 code/message 键），真因必须透出。"""
    sdk = _sdk_with_response(401, {"detail": "Invalid service token"})
    res = await sdk.get_llm_config("chat")
    assert res["success"] is False
    assert res["detail"] == "Invalid service token"


@pytest.mark.asyncio
async def test_error_envelope_message_key_still_supported():
    """Lion 自有信封 {"code":..., "message":...} 的既有解析不回归。"""
    sdk = _sdk_with_response(200, {"code": 500, "message": "internal boom"})
    res = await sdk.get_llm_config("chat")
    assert res["success"] is False
    assert res["detail"] == "internal boom"


class _KeepAliveHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        body = json.dumps({"code": 200, "data": {"value": "{}"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_cross_loop_reuse_rebuilds_client():
    """同一 client 先后跨两个 asyncio.run 复用：keepalive 连接绑死旧 loop，
    修复前请求报 Event loop is closed；修复后 loop 感知弃旧重建成功。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _KeepAliveHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = BaseAsyncClient(base_url=f"http://127.0.0.1:{port}")

        async def _hit():
            c = await client._get_client()
            resp = await c.get("/probe")
            assert resp.status_code == 200

        asyncio.run(_hit())
        asyncio.run(_hit())
    finally:
        server.shutdown()
        thread.join(timeout=2)
