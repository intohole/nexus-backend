from __future__ import annotations

from collections.abc import AsyncGenerator

from ironman.kernel import LLMExecutor
from ironman.memory.summarizer import SummaryCallOutcome, SummaryLLM
from ironman.types import LLMOptions, LLMRequest, LLMResponse, StreamChunk

LLMExecutor = LLMExecutor  # re-export：r260 B1 单源=ironman.kernel.ports（契约面不变）


class HarnessGatewayError(RuntimeError):
    pass


def ensure_gateway_route(app_name: str) -> None:
    from ironman.bootstrap import current_app_name

    from nexus.ironman import is_ironman_available
    from nexus.ironman_config import is_gateway_mode

    if not is_ironman_available():
        raise HarnessGatewayError(
            f"AgentHarness({app_name}) 未初始化：请先 nexus.startup/ensure_ironman，"
            "禁止回落到 ironman 自持 provider 直连"
        )
    if not is_gateway_mode():
        raise HarnessGatewayError(
            f"AgentHarness({app_name}) 当前不是网关模式：Lion chat.gateway 未生效，"
            "直连会失去网关观测/身份/限流"
        )
    active = current_app_name()
    if active != app_name:
        raise HarnessGatewayError(
            f"AgentHarness({app_name}) 与 ironman Bootstrap app_name={active or '(empty)'} 不一致："
            "X-App-Id 身份归因将失真"
        )


def gateway_executor(app_name: str) -> LLMExecutor:
    ensure_gateway_route(app_name)

    async def _execute(request: LLMRequest) -> LLMResponse:
        # 长生命周期 executor 每次调用复核：bootstrap 换 app / 网关模式翻转后身份门不失效（纯内存检查）
        ensure_gateway_route(app_name)
        # r270 刀8 顺刀（挑刺席裁定随刀8② 同族）：agent/harness 第六缝熔断+outcome
        # 接线——旧行为 credits 有账但零熔断零指标（同 provider 宕机时 agent loop 裸打）。
        # 键空间=默认通道（llm_provider_key(None)，与模块级 chat(llm=None) 同通道同熔断语义）。
        from ironman._facade import execute

        from nexus.circuit_breaker import get_llm_circuit, llm_provider_key, record_llm_outcome
        # r155 刀③：私有导入收编（r153 §29 ⑫ 兑现）——迁公开缝 execute（函数体
        # 属性查找门面，运行期命中插桩换绑后的 _credits_execute，credits 预检/
        # 计量/扣费语义不变；禁模块级别名=import 期绑原对象绕计量）。

        circuit = get_llm_circuit(llm_provider_key(None))
        await circuit.acquire_call()  # CircuitBreakerOpenError 直接传播=agent 面同款熔断拒绝
        try:
            result = await execute(request)
        except Exception as exc:
            # r270 评审修正①：同款失败分类——仅 provider 异常记熔断（本地/取消/中止不连坐）
            from nexus.ironman_instrument import _classify_failure

            if _classify_failure(exc) == "provider":
                await record_llm_outcome(llm_provider_key(None), exc, None)
            else:
                # r272 刀21+M7：非 provider 失败不记熔断且显式归还探测配额
                # （HALF_OPEN 名额烧穿根治的 executor 侧对称面）
                await circuit.release_neutral()
            raise
        except BaseException:
            # r272 刀21+M7：CancelledError 等中性退出归还探测配额（except Exception
            # 不捕 BaseException——旧形态此处配额只烧不还）
            await circuit.release_neutral()
            raise
        await record_llm_outcome(llm_provider_key(None), None, result)
        return result

    return _execute


def streaming_gateway_executor(app_name: str) -> LLMExecutor:
    """r170 刀1a：流式能力面 executor（R161-1 铁律消费侧直兑）。

    流式在役仓接 executor 必须暴露 generate_stream，否则 base.py 落非流分支=
    TTFT 全量等待回归（r161 陪审团指控②③）。与 gateway_executor 同源同语义：
    __call__ 即其闭包本体（身份门每调用复核+默认通道熔断+credits 经 facade 插桩
    在役）；generate_stream 增量面=熔断预检短路（OPEN 零请求）+流式委托
    _stream_engine（函数级 import=运行期属性查找，命中 credits 插桩
    _credits_stream_engine：preflight/meter/charge 不旁路，禁模块级别名绕计量，
    r155 刀③同律）+outcome 记账对称（provider 失败记熔断/中性退出归还探测配额/
    成功回落入口键——StreamChunk 无 provider 归因，r227 单源语义）。

    消费纪律：仅流式在役仓显式选用；gateway_executor 返回裸函数无该属性，
    nexus 自身 agent_harness 消费面零漂移维持非流式（r168 零漂移判例延续）。
    """
    ensure_gateway_route(app_name)
    inner = gateway_executor(app_name)

    class _StreamingExecutor:
        async def __call__(self, request: LLMRequest) -> LLMResponse:
            return await inner(request)

        async def generate_stream(self, request: LLMRequest) -> AsyncGenerator[StreamChunk, None]:
            ensure_gateway_route(app_name)
            from nexus.circuit_breaker import get_llm_circuit, llm_provider_key, record_llm_outcome

            circuit = get_llm_circuit(llm_provider_key(None))
            await circuit.acquire_call()  # OPEN=短路零请求（镜像 __call__ 拒绝语义）
            # 函数级 import=插桩换绑命中（credits preflight/计费不旁路）
            from ironman._facade_stream import _stream_engine

            completed = False
            try:
                req = request.model_copy(update={"stream": True, "stream_include_usage": True})
                async for chunk in _stream_engine(req, LLMOptions(), "agent_stream"):
                    yield chunk
                completed = True
            except Exception as exc:
                from nexus.ironman_instrument import _classify_failure

                if _classify_failure(exc) == "provider":
                    await record_llm_outcome(llm_provider_key(None), exc, None)
                else:
                    await circuit.release_neutral()
                raise
            except BaseException:
                await circuit.release_neutral()
                raise
            if completed:
                await record_llm_outcome(llm_provider_key(None), None, None)

    return _StreamingExecutor()


def summary_llm_from_gateway(app_name: str) -> "SummaryLLM":
    """r263 刀1：宿主侧 SUMMARY 摘要闭包适配构件（nexus 网关→ironman SummaryCallOutcome）。

    普查判定（r263）：全舰队 SUMMARY 策略零生产消费（build_agent_harness 零生产调用、
    Bootstrap.create 不建 harness、ironman contracts §8 休眠面登记在案）——本构件
    **入库不接线**，激活触发器=B1 首接（首个宿主 harness 会话启用 SUMMARY 策略时
    以 summarizer=StructuredSummarizer(llm_call=summary_llm_from_gateway(app)) 形态
    直兑；r263 法官 R1 形状 c+登记前置）。语义：finish_reason∈{length,content_filter}
    → SummaryCallOutcome（ironman summarize() 据此拒落盘截断摘要，pi compaction.ts:590
    纪律）；缓存命中 finish_reason="" 恒 str 返回零破坏。身份门与 gateway_executor
    同律：构造+每调用双复核。
    """
    ensure_gateway_route(app_name)

    async def _summarize(prompt: str) -> "str | SummaryCallOutcome":
        ensure_gateway_route(app_name)
        from nexus.llm import get_llm_service

        bill = await get_llm_service().chat_with_usage(
            messages=[{"role": "user", "content": prompt}],
        )
        text = str(bill.get("content") or "")
        finish_reason = str(bill.get("finish_reason") or "")
        if finish_reason in ("length", "content_filter"):
            return SummaryCallOutcome(text=text, finish_reason=finish_reason)
        return text

    return _summarize


__all__ = [
    "HarnessGatewayError",
    "LLMExecutor",
    "ensure_gateway_route",
    "gateway_executor",
    "streaming_gateway_executor",
    "summary_llm_from_gateway",
]
