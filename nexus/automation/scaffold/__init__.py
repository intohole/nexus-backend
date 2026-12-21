"""自动化任务可复用脚手架：规则/运行模型 Mixin、排程扫描、通用 CRUD 与 Router 工厂。

复用 nexus.automation 引擎；中间件不建表不碰业务数据——规则表由业务子类化 Mixin 建，
Action 由业务实现；本包只提供通用编排与 API 骨架，供各 FastAPI+SQLAlchemy 应用 import 复用。
"""
from nexus.automation.scaffold.models import AutomationRuleMixin, AutomationRunMixin
from nexus.automation.scaffold.router import build_automation_router
from nexus.automation.scaffold.schedule import (
    compute_next_run,
    execute_rule,
    rule_to_dict,
    run_to_dict,
    scan_due_rules,
)
from nexus.automation.scaffold.service import (
    create_rule,
    delete_rule,
    get_rule,
    get_run,
    latest_run,
    list_rules,
    list_runs,
    run_now,
    update_rule,
)

__all__ = [
    "AutomationRuleMixin", "AutomationRunMixin",
    "compute_next_run", "execute_rule", "scan_due_rules", "rule_to_dict", "run_to_dict",
    "create_rule", "list_rules", "get_rule", "update_rule", "delete_rule",
    "run_now", "list_runs", "get_run", "latest_run",
    "build_automation_router",
]
