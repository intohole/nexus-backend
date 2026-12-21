---
id: bp-storage-atomic-jsonl-primitive
title: 原子写与 JSONL 账本作为跨仓持久化原语的收归判据
summary: 进程级落盘「tmp+os.replace 原子写」与「JSONL 尾部读/整库回写」是无业务语义的跨仓横切原语；判断是否收归看是否 ≥2 应用同构手搓（本机普查 miniDeploy/smartCode/arcade 均有 os.replace 手搓），收归至 nexus.storage 单源后各仓只留 re-export 薄壳
type: bestpractice
project: nexus-backend
date: 2026-12-21
tags: [bestpractice, storage, consolidation]
scope: project
related: [rf-dup-scan-self-blindspot-fix]
---

# 原子写与 JSONL 账本作为跨仓持久化原语的收归判据

背景：r348 把 arcade `infra.atomic_io`（29 行 tmp+os.replace）与 `infra.jsonl_store`（34 行尾部读+原子回写）上收为 `nexus.storage` 四名（atomic_write_text/atomic_write_bytes/read_jsonl/write_jsonl）。收归判据不是「文件名像基建」，而是横向普查：本机 grep `os.replace` 在 miniDeploy（config_file_ops/agent_config/dep_restart_state）、smartCode（session/manager）等仓均有同构手搓——≥2 应用同构即证原语化成立，非伪抽象。

做法：①nexus.storage 保持零业务语义、纯函数；②消费仓只留 re-export 薄壳（arcade atomic_io/jsonl_store 三名/两名 import 面与行为零变化，7 处消费方零改动）；③`read_jsonl(path, tail)` 的 tail 语义必须与旧 `read_rows` 逐字节一致——tail 按**原始行**（含空行/坏行）截断后再过滤，不是按过滤后行截断，迁移前的守底向量要按旧行为锁死（本例首版按过滤后语义写测试当场红，翻回原始行语义才对表）。

边界：不是所有落盘都进该原语——chroma 那种「sqlite+向量目录成对快照」是带领域布局的仓内件，单消费方不收（伪抽象三问）；只有「无布局语义的整文件原子替换 / 逐行追加账本」才收。

验证：nexus `tests/test_storage.py` 6 例（文本/字节回环、JSONL 回环、尾行+坏行+空行、缺失空表、成功不残留 tmp）；arcade 消费面 45 绿；nexus 包根 `_REEXPORTS` 金集未动（storage 走子模块面，不占 165 钉面）。
