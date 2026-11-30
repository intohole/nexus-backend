from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

_PNG = b"\x89PNG\r\n\x1a\nfakepng"
_JPEG = b"\xff\xd8\xff\xe0fakejpeg"
_TXT = b"not an image"


def test_sniff_and_data_url():
    from nexus.vision import sniff_image_mime, to_data_url

    assert sniff_image_mime(_PNG) == "image/png"
    assert sniff_image_mime(_JPEG) == "image/jpeg"
    with pytest.raises(ValueError):
        sniff_image_mime(_TXT)
    expected = "data:image/png;base64," + base64.b64encode(_PNG).decode("ascii")
    assert to_data_url(_PNG) == expected


def test_normalize_images():
    from nexus.vision import VisionService

    service = VisionService()
    assert service._normalize_images("https://a.com/1.png") == ["https://a.com/1.png"]
    single = service._normalize_images(_PNG)
    assert len(single) == 1 and single[0].startswith("data:image/png;base64,")
    mixed = service._normalize_images(["https://a.com/1.png", _JPEG])
    assert mixed[0] == "https://a.com/1.png" and mixed[1].startswith("data:image/jpeg;base64,")
    with pytest.raises(ValueError):
        service._normalize_images([])
    with pytest.raises(TypeError):
        service._normalize_images([123])


@pytest.mark.asyncio
async def test_recognize_uses_gateway(monkeypatch):
    from nexus.vision import GATEWAY_VISION_PATH, VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    captured: dict = {}

    async def fake_post(self, url, json=None, headers=None):
        captured["url"] = url
        captured["payload"] = json

        class Resp:
            status_code = 200

            def json(self):
                return {"choices": [{"message": {"content": "图中是一只橘猫"}}]}

        return Resp()

    import httpx

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    answer = await service.recognize("这是什么动物", _PNG)
    assert answer == "图中是一只橘猫"
    assert captured["url"] == "http://gateway" + GATEWAY_VISION_PATH
    assert captured["payload"]["model"] == "glm-4.6v-flash"
    parts = captured["payload"]["messages"][1]["content"]
    # r112 前缀缓存友好：稳定文本前置、动态截图后置（改前断言锚定旧排列，实锚=r112 方案刀4）
    assert parts[0] == {"type": "text", "text": "这是什么动物"}
    assert parts[1]["type"] == "image_url" and parts[1]["image_url"]["url"].startswith("data:image/png")
    assert parts[1]["image_url"]["detail"] == "auto"
    meta = captured["payload"]["vision_meta"]
    assert meta["profile"] == "auto" and meta["image_count"] == 1
    assert meta["image_detail"] == "auto"


@pytest.mark.asyncio
async def test_recognize_json_parses(monkeypatch):
    from nexus.vision import VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    async def fake_chat(system, prompt, urls, temperature, feature="", profile="auto", model=None, no_cache=False):
        assert "JSON" in system
        return '```json\n{"items": ["杯子"], "count": 1}\n```'

    monkeypatch.setattr(service, "_chat_vision", fake_chat)
    result = await service.recognize_json("清点图中物品", [_PNG])
    assert result == {"items": ["杯子"], "count": 1}


@pytest.mark.asyncio
async def test_recognize_json_invalid_raises(monkeypatch):
    from nexus.vision import VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    async def fake_chat(system, prompt, urls, temperature, feature="", profile="auto", model=None, no_cache=False):
        return "完全不是 JSON 的回答"

    monkeypatch.setattr(service, "_chat_vision", fake_chat)
    with pytest.raises(RuntimeError):
        await service.recognize_json("清点图中物品", [_PNG])


@pytest.mark.asyncio
async def test_recognize_single_str_image(monkeypatch):
    from nexus.vision import VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    captured: dict = {}

    async def fake_chat(system, prompt, urls, temperature, feature="", profile="auto", model=None, no_cache=False):
        captured["urls"] = urls
        return "通过"

    monkeypatch.setattr(service, "_chat_vision", fake_chat)
    assert await service.recognize("是否合规", "https://a.com/1.png", system="审查") == "通过"
    assert captured["urls"] == ["https://a.com/1.png"]


@pytest.mark.asyncio
async def test_recognize_model_override(monkeypatch):
    from nexus.vision import VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    captured: dict = {}

    async def fake_chat(system, prompt, urls, temperature, feature="", profile="auto", model=None, no_cache=False):
        captured["model"] = model
        return "通过"

    monkeypatch.setattr(service, "_chat_vision", fake_chat)
    assert await service.recognize("看图", _PNG, model="deepseek-flash") == "通过"
    assert captured["model"] == "deepseek-flash"


@pytest.mark.asyncio
async def test_vision_meters_feature_and_charges(monkeypatch):
    import nexus.credits as credits_module
    from nexus import vision as vision_mod
    from nexus.credits import CreditsService

    service = vision_mod.VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    import httpx

    async def fake_post(self, url, json=None, headers=None):
        class Resp:
            status_code = 200

            def json(self):
                return {
                    "choices": [{"message": {"content": "ok"}}],
                    "model": "glm-4.6v-flash",
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                }

        return Resp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    credits_svc = CreditsService()
    monkeypatch.setattr(credits_module, "_credits_service", credits_svc)

    metered: dict = {}
    charged: dict = {}

    async def fake_meter(**kwargs):
        usage = getattr(kwargs.get("response"), "usage", None)
        kwargs["input_tokens"] = int(getattr(usage, "prompt_tokens", 0) or 0)
        kwargs["output_tokens"] = int(getattr(usage, "completion_tokens", 0) or 0)
        metered.update(kwargs)

    async def fake_charge(self, *, kind, app_name, request_id, model="", usage=None):
        charged.update(kind=kind, model=model, usage=usage)

    async def fake_preflight(self, kind, model=""):
        charged["preflight"] = kind

    monkeypatch.setattr(vision_mod, "report_llm_usage", fake_meter)
    monkeypatch.setattr(CreditsService, "auto_charge_llm", fake_charge)
    monkeypatch.setattr(CreditsService, "gateway_preflight", fake_preflight)

    answer = await service.recognize("这是什么", _PNG, feature="vision_read")
    assert answer == "ok"
    assert metered["kind"] == "vision"
    assert metered["feature"] == "vision_read"
    assert metered["input_tokens"] == 100
    assert metered["output_tokens"] == 20
    assert charged["preflight"] == "vision"
    assert charged["kind"] == "vision"
    assert charged["usage"] is not None
    assert charged["usage"]["input_tokens"] == 100


def test_vision_profiles_resolve():
    from nexus.vision_profiles import detail_for, plan_for, resolve_profile

    assert resolve_profile("screenshot") == "ui"
    assert resolve_profile("table") == "ocr"
    assert resolve_profile("unknown") == "auto"
    assert detail_for("ocr") == "high"
    assert detail_for("quick") == "low"
    assert detail_for("ocr", "auto") == "auto"
    assert plan_for("photo").max_side == 1568


def test_prepare_bytes_resizes_and_estimates():
    import io

    from PIL import Image

    from nexus.image_ops import estimate_tokens, prepare_bytes

    buffer = io.BytesIO()
    Image.new("RGB", (3000, 2000), (240, 240, 240)).save(buffer, format="PNG")
    payload, mime, meta = prepare_bytes(
        buffer.getvalue(), max_side=1024, target_tokens=600, lossless=False
    )
    assert mime == "image/jpeg"
    assert meta.width <= 1024 and meta.height <= 1024
    assert meta.resized is True
    assert 0 < meta.est_tokens <= 600
    assert estimate_tokens(28, 28) >= 4


def test_prepare_data_url_rewrites_png():
    import base64
    import io

    from PIL import Image

    from nexus.image_ops import prepare_data_url

    buffer = io.BytesIO()
    Image.new("RGB", (2400, 1600), (20, 40, 60)).save(buffer, format="PNG")
    raw = buffer.getvalue()
    original = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    rewritten, meta = prepare_data_url(original, max_side=800, target_tokens=400)
    assert rewritten.startswith("data:image/png;base64,")
    assert meta.width <= 800 and meta.resized is True
    assert meta.est_tokens <= 400


def test_prepare_data_url_remote_untouched():
    from nexus.image_ops import prepare_data_url

    rewritten, meta = prepare_data_url("https://a.com/x.png")
    assert rewritten == "https://a.com/x.png" and meta.width == 0


def test_vision_cache_key_stable_and_scoped():
    from nexus.vision_cache import VisionCache

    base = dict(app="app", profile="ocr", detail="high", model="glm-4.6v-flash",
                system="sys", prompt="q", image_keys=["a", "b"])
    assert VisionCache.make_key(**base) == VisionCache.make_key(**base)
    changed = dict(base, prompt="q2")
    assert VisionCache.make_key(**base) != VisionCache.make_key(**changed)
    changed_app = dict(base, app="other")
    assert VisionCache.make_key(**base) != VisionCache.make_key(**changed_app)


@pytest.mark.asyncio
async def test_recognize_cache_hit_skips_second_call(monkeypatch):
    from nexus.vision import VisionService

    service = VisionService()
    service._base_url = "http://gateway"
    service._api_key = "sk-test"
    service._model = "glm-4.6v-flash"
    service._resolved = True

    calls: list = []

    async def fake_post(self, url, json=None, headers=None):
        calls.append(url)

        class Resp:
            status_code = 200

            def json(self):
                return {
                    "choices": [{"message": {"content": "缓存命中测试"}}],
                    "model": "glm-4.6v-flash",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }

        return Resp()

    import httpx

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    first = await service.recognize("缓存唯一问题", _PNG)
    second = await service.recognize("缓存唯一问题", _PNG)
    assert first == second == "缓存命中测试"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_model_chain_keeps_declared_vision_family():
    """r272 刀24（狩猎C P2）：非视觉守卫不得误伤 glm-4.5v 家族。

    模块 docstring 自述支持 GLM-4.5V；旧形态 startswith 白名单只有 glm-4.6v
    前缀，显式 model="glm-4.5v" 被静默改派 glm-4.6v-flash 且降档 census 记成
    「救援」。钉死：glm-4.5v 起点保持原样，链首=自身。"""
    from nexus.vision import VisionService

    service = VisionService()
    chain = service._model_chain("glm-4.5v")
    assert chain[0] == "glm-4.5v", f"glm-4.5v 被改派：{chain}"


@pytest.mark.asyncio
async def test_recognize_reraises_credits_error():
    """r272 刀25（狩猎C P3）：recognize 不吞 CreditsInsufficientError。

    recognize_json 已有同款豁免（形制不一）；缺豁免时欠费用户一次调用跑满
    升档链（多次 preflight+告警）且把计费失败记成模型回退 census。钉死：
    首候选 CreditsInsufficientError 即抛，升档链零展开（旧形态 except Exception
    吞进 last_error 跑满链）。"""
    from nexus.credits import CreditsInsufficientError
    from nexus.vision import VisionService

    service = VisionService()
    calls = {"n": 0}

    async def _credits_fail(*args, **kwargs):
        calls["n"] += 1
        raise CreditsInsufficientError("balance exhausted")

    service._chat_vision = _credits_fail

    async def _no_config(*args, **kwargs):
        return None

    service._resolve_config = _no_config
    with pytest.raises(CreditsInsufficientError):
        await service.recognize("图里是什么", images=["data:image/png;base64,AAAA"])
    assert calls["n"] == 1, f"欠费仍烧满升档链：{calls['n']} 次调用"


def test_plan_for_model_caps_deepseek_vision_tokens():
    from nexus.vision_profiles import plan_for, plan_for_model, token_cap_for

    assert token_cap_for("deepseek-flash") == 1024
    assert token_cap_for("DeepSeek-Flash-1017") == 1024
    assert token_cap_for("glm-4.6v-flash") is None
    assert plan_for_model("ocr", "deepseek-flash").target_tokens == 1024
    assert plan_for_model("ocr", "glm-4.6v-flash") == plan_for("ocr")
    assert plan_for_model("quick", "deepseek-flash").target_tokens == plan_for("quick").target_tokens


def test_prepare_data_url_respects_model_token_cap():
    import base64
    import io

    from PIL import Image

    from nexus.image_ops import prepare_data_url
    from nexus.vision_profiles import plan_for_model

    buffer = io.BytesIO()
    Image.new("RGB", (2600, 1300), (240, 240, 240)).save(buffer, format="PNG")
    original = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    plan = plan_for_model("ocr", "deepseek-flash")
    _, meta = prepare_data_url(original, max_side=plan.max_side, target_tokens=plan.target_tokens)
    assert meta.est_tokens <= 1024
