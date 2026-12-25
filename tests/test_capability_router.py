import asyncio

from nexus.capability_router import Capability, CapabilityRouter

CAPS = [
    Capability("scene", "可浏览漫游的 3D 场景", keywords=("场景", "看房")),
    Capability("game", "有玩法的小游戏", keywords=("射击", "闯关")),
]


def test_keyword_fast_path_without_llm() -> None:
    router = CapabilityRouter(CAPS, enable_llm=False)
    res = asyncio.run(router.route("做个可浏览的场景看看"))
    assert res.chosen == "scene"
    assert res.via == "keyword"
    assert res.surfaced[0]["name"] == "scene"


def test_llm_generalizes_without_keyword() -> None:
    async def fake_llm(query, candidates, system):
        return {"name": "scene", "confidence": 0.92}

    router = CapabilityRouter(CAPS, llm_fn=fake_llm)
    res = asyncio.run(router.route("我想在里面走来走去参观一下"))
    assert res.chosen == "scene"
    assert res.via == "llm"
    assert res.confidence >= 0.9


def test_llm_low_confidence_yields_none() -> None:
    async def fake_llm(query, candidates, system):
        return {"name": "scene", "confidence": 0.1}

    router = CapabilityRouter(CAPS, llm_fn=fake_llm, min_confidence=0.5)
    res = asyncio.run(router.route("随便来点东西"))
    assert res.chosen is None


def test_llm_returns_unknown_ignored() -> None:
    async def fake_llm(query, candidates, system):
        return {"name": "not_a_cap", "confidence": 0.99}

    router = CapabilityRouter(CAPS, llm_fn=fake_llm)
    res = asyncio.run(router.route("随便"))
    assert res.chosen is None


def test_progressive_disclosure() -> None:
    caps = [Capability("x", "描述X", body="FULL-BODY")]
    router = CapabilityRouter(caps, enable_llm=False)
    assert router.body("x") == "FULL-BODY"
    assert router.summaries() == [{"name": "x", "description": "描述X"}]


def test_llm_failure_falls_back_to_keyword() -> None:
    async def boom(query, candidates, system):
        raise RuntimeError("gateway down")

    router = CapabilityRouter(CAPS, llm_fn=boom)
    res = asyncio.run(router.route("做个场景"))
    assert res.chosen == "scene"
    assert res.via == "keyword"
