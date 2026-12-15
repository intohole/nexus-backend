---
id: s266-nexus-deadcode-batch-verdicts
title: S266 nexus 死码批收官四判例
summary: 批量 __all__ 摘名按元素名删禁按行号（同行连带摘活名事故）；vendor 副本≠消费；零消费模块专测陪葬；普查器流式两遍法防 OOM
type: 判例
project: nexus-backend
date: 2026-12-08
tags: [判例]
scope: project
related: []
---

# S266 nexus 死码批收官四判例

2026-12-08 S266（offpeak-ade4406a·nexus 1.242.0 dbd1e15 五节点上产）：
1. 批量 __all__ 摘名必须按元素名精准删，禁按 AST elt.lineno 删行——多名同行形态连带摘掉活名（scheduler_gate 六名被清空，REL 门禁 scripts/s219_rel_surface_gate.py FAIL 清单机器防线逮住）。
2. 零生产消费模块判死时专测陪葬同删（test_s82 只测零消费面 get_web_search_service）——先判对象生死再判测试归属；「tests/ 属消费面」边界=被测对象活时测试才算消费证据。
3. vendor 打包副本≠活消费（goldenFish build.sh cp -R 整包复制）——死码裁定看源码 import 面；删源码后副本下次打包自动瘦身。
4. 词面普查器流式两遍法（全量 token 倒排 OOM exit 137）+显式排除 build/**；同名噪音逐桶排除（register_provider ext=578 全系无关同名物）。
级联死判据：消费者死则被消费者唯一活链断（web_search.py:10 SearchRecency 链），逐级复查兄弟消费。报告 offpeak/rounds/2026-12-08-s266-nexus-deadcode-batch.md
