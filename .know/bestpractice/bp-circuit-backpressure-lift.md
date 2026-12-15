---
id: bp-circuit-backpressure-lift
title: 熔断背压闸业务仓收归平台原语的薄壳迁移范式
summary: 薄壳保留 API 面+delegate 平台原语+捕平台异常转业务异常三件套，clock 必须经 lambda 延迟求值保 monkeypatch 兼容；消费侧连续 OPEN 退避 2^n 封顶 4 倍治窗尾探测循环，恢复延迟只牺牲一个窗长
type: bestpractice
project: nexus-backend
date: 2026-12-10
tags: [bestpractice, pattern]
scope: project
related: []
---

# 熔断背压闸业务仓收归平台原语的薄壳迁移范式

背景：S274 在 financialKG 业务仓落地 80 行 CircuitBackpressureGate 后，S275 上收为 nexus.circuit_backpressure 平台原语（六应用同指纹全舰队可消费）。
做法：①薄壳保留 API 面（get_circuit_gate 单例+方法签名零改）+内部 delegate；②捕平台 CircuitBackpressureSkip 转抛业务 CircuitBackpressureError（GenerationError 契约面保真，三调用点零改）；③clock 经 lambda 延迟求值——平台 gate 构造时绑 clock 会破测试 monkeypatch 模块 time 判例；④连续 OPEN 退避：record_open 连续开窗窗长 2^n 封顶 4 倍+record_success 清零，治窗尾探测循环（生产 19:21-19:23 序列实锚，凌晨不可达 3h 循环 360→45）。
观测窗判读纪律：同窗对照+真实调用痕双证（昨日 2713 行 vs 今日 0 行+57 行调用痕），防零调用假达标。
验证：nexus 1864 绿+financialKG 466 绿零回归；生产装配断言四绿（venv312 实跑）。来源=S275 整包 offpeak/rounds/2026-12-10-s275-backpressure-primitive-lift.md。
