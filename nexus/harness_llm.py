from __future__ import annotations

from ironman.kernel import LLMExecutor
from ironman.memory.summarizer import SummaryCallOutcome, SummaryLLM
from ironman.types import LLMRequest, LLMResponse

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
    "summary_llm_from_gateway",
]
