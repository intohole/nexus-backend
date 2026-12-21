---
id: bp-llm-trace-evidence-layer
title: LLM 全量取证层收归——存储核心上移 nexus + 业务仓薄壳留测试钩子
summary: 取证层（逐笔载荷/账单/错误落盘）是跨 LLM 应用的通用能力，存储核心（分桶/体积帽/blob 溢出滚动/保留期清扫/fail-open）上移 nexus.llm_trace；业务仓只留落盘根与分桶字段名薄壳，并保留 _dir/MAX_FILE_BYTES 等模块钩子供测试 monkeypatch——调用前 _sync() 把钩子值 configure 下发，行为逐项等价
type: bestpractice
project: nexus-backend
date: 2026-12-21
tags: [bestpractice, llm, observability, consolidation]
scope: project
related: [bp-storage-atomic-jsonl-primitive]
---

# LLM 全量取证层收归——存储核心上移 nexus + 业务仓薄壳留测试钩子

背景：r350 把 arcade `infra/llm_trace.py`（328 行）收归为 `nexus.llm_trace`。取证层与聚合观测面分工——usage 计量/平台 metrics 只落计数账单，**不落载荷原文**；取证层是唯一「看调用原文」的排障面，所有 LLM 应用都需要。

收归判据：能力属「零业务语义 + 跨应用」的横切面（record 的 caller/face/task_type 均通用），非单应用领域逻辑；且与 usage/atom 原语族互补（storage=落盘原语，llm_trace=载荷取证，usage=计量）。

做法（关键在**保面**）：
①nexus 只做通用存储核心——`configure(root, scope_field, retention_days, max_file_bytes, field_cap_chars)` 参数化落盘根/分桶字段名/帽；record 用 `_scope_field` 动态命名分桶键，故 arcade 传 `scope_field="gid"` 即保持 entry["gid"] 形状；
②业务仓薄壳**不要**直接 alias 到 nexus——否则 arcade `test_r107` 对模块级 `_dir`/`MAX_FILE_BYTES` 的 monkeypatch 会失效（打到薄壳模块名，nexus 内部不读）；正确形态=薄壳保留这些模块钩子函数/变量 + 每次公开调用前 `_sync()` 读钩子值 configure 下发；
③sweep 默认参数在薄壳层用 `RETENTION_DAYS` 显式绑定，避免默认值捕获漂移。

边界：域内专属的 gid/stage/attempt 语义与落盘根仍留业务仓；nexus 只承载可复用的落盘/体积/清扫机制。

验证：nexus `test_llm_trace` 7 例；arcade `test_r107` 7 例（四出口+分桶+error 独立+sweep+超帽）+ 全量 2137 绿零回归；prompt-face 快照受控重生成（仅撤 llm_trace 字符串指纹，渲染面不变）。
