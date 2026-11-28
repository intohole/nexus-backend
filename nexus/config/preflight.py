"""启动期配置预检原语：对 Settings 构造输入面做三态显影（missing/extra/empty）。

对照正典：smartCode r32「启动 fail-loud 必先预检线上实文件」+ pydantic-settings
构造期 fail-fast（本原语补「构造前体检+报告显影」半边，不替代构造期校验）。
默认 warn 显影不阻断启动；fail_loud=True 时任一 finding 拒绝（ConfigPreflightError）。
"""
from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings

logger = logging.getLogger("nexus.config.preflight")


class ConfigPreflightError(Exception):
    """fail_loud 门触发：配置预检发现 finding，拒绝以当前配置启动。"""


@dataclass
class PreflightFinding:
    kind: str
    key: str
    detail: str


@dataclass
class PreflightReport:
    label: str
    findings: list[PreflightFinding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.findings

    def summary(self) -> str:
        if not self.findings:
            return f"[{self.label}] 配置预检通过（0 findings）"
        by_kind: dict[str, list[str]] = {}
        for f in self.findings:
            by_kind.setdefault(f.kind, []).append(f.key)
        parts = [f"{kind}×{len(keys)}({', '.join(keys[:5])})" for kind, keys in by_kind.items()]
        return f"[{self.label}] 配置预检 {len(self.findings)} findings: " + "; ".join(parts)


def _case_sensitive(settings_cls: type[BaseSettings]) -> bool:
    return bool(settings_cls.model_config.get("case_sensitive", False))


def _fold_key(key: str, case_sensitive: bool) -> str:
    return key if case_sensitive else key.casefold()


def _is_nested_settings(annotation: object) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseSettings)


def _check_section(
    settings_cls: type[BaseSettings],
    provided: Mapping[str, object],
    report: PreflightReport,
    allow_empty: Collection[str],
    prefix: str,
) -> None:
    case_sensitive = _case_sensitive(settings_cls)
    fields: dict[str, FieldInfo] = settings_cls.model_fields
    field_keys = {_fold_key(k, case_sensitive): k for k in fields}
    allow_empty_folded = {_fold_key(k, case_sensitive) for k in allow_empty}
    provided_keys: dict[str, str] = {}
    for raw_key in provided:
        folded = _fold_key(str(raw_key), case_sensitive)
        provided_keys.setdefault(folded, str(raw_key))
    for folded, canonical in field_keys.items():
        info = fields[canonical]
        if info.is_required() and folded not in provided_keys:
            report.findings.append(PreflightFinding("missing", f"{prefix}{canonical}", "required 字段在 provided 输入面缺失"))
    for folded, raw_key in provided_keys.items():
        if folded not in field_keys:
            report.findings.append(PreflightFinding("extra", f"{prefix}{raw_key}", "未知键（将被 extra 策略吞掉或收进 extra dict）"))
            continue
        value = provided[raw_key]
        canonical = field_keys[folded]
        info = fields[canonical]
        if isinstance(value, str) and value == "" and folded not in allow_empty_folded:
            report.findings.append(PreflightFinding("empty", f"{prefix}{canonical}", "空串值将作为真值进入 Settings"))
        if _is_nested_settings(info.annotation) and isinstance(value, Mapping):
            sub_cls = info.annotation
            _check_section(sub_cls, value, report, allow_empty, prefix=f"{prefix}{canonical}.")


def run_config_preflight(
    settings_cls: type[BaseSettings],
    provided: Mapping[str, object],
    *,
    fail_loud: bool = False,
    allow_empty: Collection[str] = (),
    label: str = "",
) -> PreflightReport:
    report = PreflightReport(label=label or settings_cls.__name__)
    _check_section(settings_cls, provided, report, allow_empty, prefix="")
    for f in report.findings:
        logger.warning("[%s] %s: %s", report.label, f.key, f.detail)
    logger.info("%s", report.summary())
    if fail_loud and report.findings:
        raise ConfigPreflightError(report.summary())
    return report


def preflight_nexus_config(*, fail_loud: bool = False) -> PreflightReport:
    """对 ConfigFactory 当前 raw yaml 面（NexusConfig 输入源）跑三态预检。"""
    from nexus.config.factory import ConfigFactory
    from nexus.config.models import NexusConfig

    return run_config_preflight(
        NexusConfig,
        ConfigFactory.get_raw_yaml(),
        fail_loud=fail_loud,
        label="NexusConfig",
    )
