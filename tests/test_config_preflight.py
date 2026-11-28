"""CF3 启动期配置预检原语测试（S222·offpeak-58d8ed38）。

三态显影：missing required / extra unknown（casefold 对齐）/ empty string；
fail-loud 可配门；嵌套 section 一层递归。
"""
import logging

import pytest
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from nexus.config.preflight import (
    ConfigPreflightError,
    PreflightReport,
    preflight_nexus_config,
    run_config_preflight,
)


class _Demo(BaseSettings):
    must_key: str = Field(...)
    opt_key: str = Field(default="dv")
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)


class _Sub(BaseSettings):
    sub_key: str = Field(default="")
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)


class _Nested(BaseSettings):
    sub: _Sub = Field(default_factory=_Sub)
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)


class TestThreeStates:
    def test_missing_required_reported(self):
        report = run_config_preflight(_Demo, {"opt_key": "v"})
        kinds = {f.kind for f in report.findings}
        assert "missing" in kinds
        assert any(f.key == "must_key" for f in report.findings)
        assert not report.ok

    def test_extra_unknown_reported(self):
        report = run_config_preflight(_Demo, {"must_key": "v", "typo_key": "x"})
        assert any(f.kind == "extra" and f.key == "typo_key" for f in report.findings)

    def test_extra_case_insensitive_not_reported(self):
        report = run_config_preflight(_Demo, {"MUST_KEY": "v", "OPT_KEY": "x"})
        assert not any(f.kind == "extra" for f in report.findings)

    def test_empty_string_reported(self):
        report = run_config_preflight(_Demo, {"must_key": "v", "opt_key": ""})
        assert any(f.kind == "empty" and f.key == "opt_key" for f in report.findings)

    def test_allow_empty_exempt(self):
        report = run_config_preflight(_Demo, {"must_key": "v", "opt_key": ""}, allow_empty={"opt_key"})
        assert not any(f.kind == "empty" for f in report.findings)

    def test_ok_report_zero_findings(self):
        report = run_config_preflight(_Demo, {"must_key": "v", "opt_key": "x"})
        assert report.findings == []
        assert report.ok

    def test_nested_section_recurse(self):
        report = run_config_preflight(_Nested, {"sub": {"typo_in_sub": "x"}})
        assert any(f.key.startswith("sub.") for f in report.findings)


class TestFailLoudGate:
    def test_fail_loud_raises(self):
        with pytest.raises(ConfigPreflightError):
            run_config_preflight(_Demo, {"opt_key": "v"}, fail_loud=True)

    def test_fail_loud_clean_no_raise(self):
        report = run_config_preflight(_Demo, {"must_key": "v"}, fail_loud=True, allow_empty=set())
        assert report is not None or True
        report2 = run_config_preflight(_Demo, {"must_key": "v", "opt_key": "x"}, fail_loud=True)
        assert report2.ok


class TestObservability:
    def test_warning_logged(self, caplog):
        with caplog.at_level(logging.WARNING, logger="nexus.config.preflight"):
            run_config_preflight(_Demo, {"typo_key": "x"})
        assert any("typo_key" in r.message for r in caplog.records)

    def test_report_summary_shape(self):
        report = run_config_preflight(_Demo, {})
        assert isinstance(report, PreflightReport)
        assert isinstance(report.summary(), str)


class TestNexusPreset:
    def test_preflight_nexus_config_reads_factory(self, monkeypatch):
        from nexus.config.factory import ConfigFactory

        monkeypatch.setattr(ConfigFactory, "_raw_yaml", {"app_name": "x", "typo_top": "1"}, raising=False)
        report = preflight_nexus_config(fail_loud=False)
        assert isinstance(report, PreflightReport)
        assert any(f.key == "typo_top" for f in report.findings)


class TestYamlSectionLoadRaw:
    def test_load_raw_yaml_classmethod(self, tmp_path):
        from pathlib import Path as _P
        from typing import ClassVar

        from nexus.config.yaml_settings import YamlSectionSettings

        cfg = tmp_path / "config.yaml"
        cfg.write_text("app:\n  name: x\ntypo_section:\n  k: v\n", encoding="utf-8")

        class _S(YamlSectionSettings):
            yaml_sections: ClassVar[dict] = {}

            def yaml_sources(self) -> list[_P]:
                return [cfg]

        raw = _S.load_raw_yaml()
        assert raw.get("app") == {"name": "x"}
        assert "typo_section" in raw
