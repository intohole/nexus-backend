- **1.232.0 (2026-12-06)**: **fix(backup)**: `_backup_one` 对账竞态根治——src counts 快照基线读取提前到 VACUUM INTO 之前（T-1 时点），活库写入（deferred 60s 后应用已活每秒插入）不再使 `bak_n >= src_n` 误判 fail 删产物（S255 实锚：master health_check_logs 三连 fail，60s 窗新增 15-40 行）；残余=秒级删除窗实践零。守底 test_backup_snapshot_counts_survive_concurrent_insert（VACUUM 后追加 40 行断言 ok）。pytest backup 四文件 45 绿。

# Changelog

## [1.281.2] - 2026-12-30

- 任务订阅：`JobManager(replay=True)` 支持按运行及游标回放短期事件；`replay_cursor` 返回起始游标，`open_replay` 校验运行与属主。`sse_data_line` 支持 `event_id`。默认关闭，不影响旧订阅者，不保证跨进程或跨重启回放。
- 补录已合并公开面：`nexus.capability_router` 的 `Capability`、`CapabilityRouter`、`RouteResult`、`default_llm_fn`；`nexus.prompt_evolve` 的 `ChatResult`、`EvalResult`、`Field`、`Genome`、`LlmClient`、`Probe`、`PromptTarget`、`check_field`、`coverage`、`estimate_tokens`、`evolve`、`measure`、`parse_json`。
- 上述优化器子模块还公开 CLI `main`、客户端常量 `DEFAULT_BASE_URL` 和 `DEFAULT_MODEL`、引擎 `anchors_ok`、`crossover`、`mutate`、`tournament`，以及模型常量 `INFEASIBLE`。
- 归档此前未落文档的网关动态发现、向量调用计费和 JWKS 刷新限频变更；本记录不触发部署。
- 新增 `nexus.kg_sdk` 公开面 `KgSDK`（financialKG 服务客户端：实体关系上下文 / 内容摄入 / 公司代码回填），消费方 goldenStock 证据包图谱关系面、新闻喂养与公司代码同步。

## [1.281.0] - 2026-12-25

### 去写死收口续：AIGC 成本所有权迁移 + 计费网关结构化 + 包根钉面补齐

- **refactor(aigc/volc)［成本所有权迁移］**: `DashscopeClient/KlingClient/VolcArkClient` 的 `*_cost_cents` 默认值由舰队基准价改为 **0（未定价）**，定价所有权交各业务显式注入——PiYing 显式传 wanx=14/cosy=1/kling=350，arcade 显式传 seedream=21，数值不变故计费等价。
- **refactor(credits_gateway)**: `lite_grace` 分支 details 增结构化 `reason="lite_grace"` 供前端按 code 映射文案（`轻量模型免费保障已关闭` 仍作 fallback，彻底下沉待前端映射）。
- **test(包根钉面)**: `test_init_reexport_progressive` 的 golden 集补齐已合并导出 `Job/JobQueue/JobWorker/ensure_job_queue/get_job_metrics`（nexus.job_queue）与 `HybridRetriever/RetrievalHit/SearchChannel/rrf_fuse/weighted_fuse`（nexus.retrieval），附消费证据（job_queue 多业务作业执行、retrieval 检索融合原语）。

## [1.280.0] - 2026-12-25

### 中间件深度 review 13 项修复（限流小时窗 / 取证顺序 / 作业取消态 / 去写死收归）

- **fix(rate_limit)［小时窗］**: `RateLimitMiddleware` 小时窗改按生效档（路由 `PathRule` / Lion 覆盖）建窗并随档重建（新增 `_hour_bucket`，与分钟窗同构）——修复按路由小时限流在全局 `global_rph=0` 时全量 429、以及 Lion 小时级动态覆盖失效。
- **fix(llm_trace)［取证顺序］**: `_trace_files` 改「旧→新」枚举，`tail_lines`/`read_traces` 返回最新记录（原跨天/分片时取到最旧）。
- **fix(job_queue)［取消态］**: `fail()` 增 `state==RUNNING` 守卫、`cancel()` 清租约字段，杜绝已取消作业被执行异常复活重排。
- **fix(job_queue)［审计持引用］**: 审计/告警钩子改用 `nexus.utils.spawn_background` 持有 Task 引用（防 GC 静默丢弃审计/告警）。
- **fix(asset_service)［越界/可见性］**: `LocalByteStore._path` 改 `parents` 包含判定（原裸 `startswith` 可越界到同级同前缀目录）；可见性抽 `VIS_PUBLIC/VIS_PRIVATE` 常量。
- **fix(aigc)［错误归类/阻塞读/去写死］**: 轮询与下载统一归 `AigcError`（`raise_for_status`+JSON 兜底）；读图改 `asyncio.to_thread`；轮询间隔/超时/prompt 截断抽模块常量；`*_cost_cents` 抽 `_DEFAULT_*` 具名常量（默认值不变，非对应租户须显式注入）。
- **fix(volc)**: 同步读图改 `asyncio.to_thread`；成本单价抽具名常量。
- **fix(credits_gateway)**: 钱包路由抽 `WALLET_URL` 常量去重。
- **refactor(feature_flags/rate_limit)**: 布尔环境变量解析统一走 `nexus.utils.safe_bool` 单源（消除含/不含 `on` 的分叉）。
- **refactor(automation/scaffold)**: 字段长度 `80/300` 与默认名抽常量跨层单源。
- **公开面（自 1.277.0 未发版累积）新导出**：`nexus.agent_toolkit`（WorkspaceFS/WorkspaceCaps/WorkspaceError/Validator/render_lines/build_workspace_registry/build_workspace_tools）、`nexus.kit_sdk_base`（KitSpec/request/get_bytes/resolve_base_url/available/task_header/error_detail/wait_task）、`nexus.lion_watch`（LionWatcher）、`nexus.feature_flags`（get_flag/register_feature_flag）、`nexus.llm_budget`（register_task_alias/register_task_budget/register_task_type_neutral）。
- **守底**：新增 5 条回归测试（限流小时窗×2 / 多天取证顺序 / 取消不复活 / aigc 5xx 归 AigcError）；除并行会话 WIP 的 surface 门禁外全量绿。

## [1.277.0] - 2026-12-24

### 底座审计/告警与延迟分位（r355·nexus.job_queue·JobAuditor + 延迟直方图）

- **feat(job_queue)［审计/告警钩子］**: 新增 `JobAuditor(app_code, alert_on_failure=...)`——`on_success`/`on_failure` 同步签名直供 `JobWorker`，内部 fire-and-forget 调度协程：成功/失败经 `nexus.audit.log_audit` 落库（resource_type=job，detail 含 queue/kind/attempt/error，失败 status_code=500），失败可选 `send_admin_email` 告警；无事件循环时安全跳过、外部依赖异常只记 warning，绝不反噬执行主链。
- **feat(job_queue)［延迟分位桶］**: `JobMetrics` 增延迟直方图——成功延迟按 `request_metrics.BUCKET_BOUNDS` 分桶（全局 + 按队列），`snapshot()` 新增 `latency_ms.p50/p95/buckets` 与 `by_queue_latency`，复用 `percentile_from_buckets` 单源口径。
- 守底：`tests/test_job_queue.py` 增至 28 例（新增 延迟分位快照 / JobAuditor 审计+告警派发；后者以 monkeypatch 桩替换 `log_audit`/`send_admin_email` 验证接线，不打真网）。
- 射程外：审计/告警为旁路 best-effort，不重试不记账；`JobAuditor` 不含用户维度（作业无登录态），需要用户通知由业务 executor 自理。

## [1.276.0] - 2026-12-24

### 底座可观测与运维收口（r354·nexus.job_queue·指标/自动修剪/审计钩子）

- **feat(job_queue)［指标接观测面］**: 新增 `JobMetrics`（`record`/`snapshot`/`flush_to_store`，构造纯内存零 IO），按「事件×队列×kind」累计 started/succeeded/failed/released/lost 与成功延迟，`flush_to_store` 落 `MetricsStore`（key=`jobs`），与 `request_metrics`/`llm_metrics` 同一套观测机制；`get_job_metrics()` 单例供常驻 worker 进程消费，`snapshot()` 出 JSON 可挂内部端点/探针聚合。
- **feat(job_queue)［定时修剪助手］**: `make_prune_task(queue, older_than_seconds, limit)` 返回可直接注册的协程；`register_prune_job(scheduler, queue, ...)` 一行把队列终态行超期清理挂成 `nexus.scheduler` interval 任务，防队列表无界增长。
- **feat(job_queue)［审计钩子］**: `JobWorker` 增 `metrics` / `on_success(job,result)` / `on_failure(job,error)` 旁路——成功/失败回调与指标记录全部 try 包裹，回调异常绝不反噬执行主链；失败回调带原始错误文案供审计。
- 守底：`tests/test_job_queue.py` 增至 26 例（新增 指标快照 / worker 钩子+指标 / 修剪任务 / 修剪任务注册）。
- 射程外：指标为进程内累计（重启经 store 恢复总量），非跨进程实时聚合；多 worker 各进程各自 flush，聚合看板按 app 维度汇总。

## [1.275.0] - 2026-12-24

### 多业务共用底座增强（r353·nexus.job_queue·多队列 worker + 批量/观测）

- **feat(job_queue)［多队列 worker］**: `JobWorker` 由「单队列」扩展为可传 `JobQueue | Sequence[JobQueue]`——一个 worker 进程加权轮询多条业务队列（`weights` 按队列名配份额，默认等权），领取/心跳续租/完成失败/释放均按任务所属队列路由；不同业务天然隔离又共用一批算力，降运维成本。
- **feat(job_queue)［批量与观测］**: `enqueue_many(items)` 一次事务批量入队（逐行 SAVEPOINT 隔离，去重冲突行返回 None 不拖垮整批）；`list_jobs(state, limit)` 按状态列作业供后台/运维观测。
- 守底：`tests/test_job_queue.py` 增至 22 例（新增 批量入队含去重 / 按状态列作业 / 多队列公平轮转）。
- 射程外：权重只做「份额轮询」，非严格令牌桶公平；跨机分布式仍靠队列唯一约束+租约（SQLite 单写者域内，换 Postgres 复用同索引与 SKIP LOCKED）。

## [1.274.0] - 2026-12-24

### 通用持久化作业队列中间件（r352·nexus.job_queue·租约队列 + 消费运行时）

- **feat(job_queue)［新模块 nexus.job_queue］**: 跨进程可恢复的作业队列原语——`JobQueue`（`enqueue` 去重/延迟入队 · `claim` 租约认领 · `heartbeat`/`heartbeat_many` 续租 · `complete`/`fail` 退避重试 · `release` 优雅释放 · `cancel` · `reset_stale` 陈旧回收 · `prune` 终态修剪 · `get`/`counts`/`stats`）+ `JobWorker` 消费运行时（`process_one`/`run_once`/`start`/`stop`）。对齐业界 at-least-once 租约模型：`claimed_by`+心跳租约保证同一时刻仅一方执行；执行中后台按 `heartbeat_interval` 续租，续租 0 行（失锁/被取消/被接管）即取消执行上下文；失败按 `base_delay × 2^(attempt-1)` 夹 `max_delay` 且可选抖动退避（`available_at` 承载延迟可见，未到期不认领）；只有租约持有者能置完成；优雅停机到 deadline 仍在飞则取消并释放租约回队列即时接手。局级去重靠部分唯一索引 `uq_nexus_jobs_active (queue, dedup_key) WHERE state IN ('queued','running')`——约束落库即跨进程、跨重启一致，替代各仓手搓的进程内 in-flight set。认领「选 id → 条件 UPDATE 判 rowcount」两段式，SQLite 写串行保证并发只有一方成功，单/多 worker 通用（换 Postgres 该索引与语义同样成立）。
- 模型 `JobRecord` 挂 nexus Base（同 Base 应用 create_all 自动建表），独立 Base 应用调 `ensure_job_queue` 补建；业务只提供协程 executor 与去重键/重试次数/优先级/退避参数，中间件不碰业务数据。
- 交叉验证（2026 外部最佳实践）：租约+条件续租、失锁即取消执行、`available_at`+指数退避抖动、只持有者置完成、优雅停机释放租约、at-least-once+幂等键——见提交说明来源。
- 守底：`tests/test_job_queue.py` 19 例（入队认领完成往返 / 去重活跃约束与终态释放 / 失败重试到终态 / 优先级次序 / 取消 / 陈旧回收 / kinds 过滤 / 延迟不可认领 / 退避延迟重试 / 完成需持锁 / 心跳失锁检测 / 释放无惩罚重排 / 终态修剪 / stats 快照 / worker 一次性消费 / worker 失败落终态 / 心跳失锁取消执行 / 优雅停机释放 / 建表幂等）。
- 射程外（诚实边界）：不建业务表逻辑、不解业务载荷、不做跨机分布式锁（SQLite 单写者域内建；换 Postgres 时该索引与语义同样成立）；arcade 生成执行器拆分待业务侧单独一轮消费本原语。

## [1.273.0] - 2026-12-23

### scultaKit 素材语义 SDK 收归中间件（nexus.scultakit_sdk）

- **feat(scultakit_sdk)**: 新增 `nexus/scultakit_sdk/` 高层语义客户端——`submit_asset(description)` 提交文字/图片描述给 scultaKit 异步素材任务（202 即返 task_id，不阻塞大模型执行），`get_asset_task/wait_asset` 轮询状态，`fetch_asset_glb/fetch_asset_preview` 取回 GLB/预览（GLB 完整性三件校验），`generate_asset` 组合便捷入口；公开面只暴露语义 `AssetTask/AssetRef/AssetResult/AssetAnnotation`，不暴露 DSL/prop/params 等底层实现细节。
- 守底：`tests/test_scultakit_sdk.py` 12 例（寻址/discovery 回落/提交与 429/坏响应拒收/轮询与超时失败/GLB 截断拒收/组合入口/取消）。
- **chore(deps)**: `ironman-llm` 钉版 0.85.0→0.87.0，对齐平台 managed_deps（ironman 0.87.0），解除提交门禁漂移。

## [1.272.1] - 2026-12-21

### 自动化任务可复用脚手架上收（nexus.automation.scaffold）

- **feat(automation)**: 新增 `nexus/automation/scaffold/`——规则/运行模型 `AutomationRuleMixin`/`AutomationRunMixin`、排程计算与到期扫描 `compute_next_run`/`execute_rule`/`scan_due_rules`、通用规则/运行 CRUD、通用 `build_automation_router` Router 工厂（模型/引擎/认证/会话/响应全注入，不绑定业务）。中间件仍不建表不碰业务数据：规则表由业务子类化 Mixin 建、Action 由业务实现。
- **chore(deps)**: `ironman-llm` 钉版 0.83.1→0.85.0，对齐平台 managed_deps 规范（节点 venv312 实装 0.85.0），解除提交门禁漂移。
- 守底：`tests/test_automation_scaffold.py` 4 例（排程/Mixin 列/Router 工厂装配/序列化）。

## [1.272.0] - 2026-12-21

### LLM 取证全链可观测（r351·request_id 贯穿取证行）

- **feat(llm_trace)［request_id 关联］**: `nexus.llm_trace.record` 自动为每笔取证行附加当前 `request_id`（默认取 `nexus.context.get_request_id`，可用 `configure(request_id_provider=...)` 覆盖）；无请求语境则不附加（零污染）。打通「HTTP 请求 → LLM 调用 → 取证行」全链可追，是 O7 观测面收口。arcade 薄壳自动继承，无需改动。
- 守底：`tests/test_llm_trace` 新增 3 例（provider 覆盖 / 从 nexus.context 取值 / 缺失不附加），共 10 例全绿；arcade `test_r107` 7 例零回归（request_id 为附加字段，不改既有 entry 形状）。

## [1.271.0] - 2026-12-21

### LLM 全量取证层收归（r350·nexus.llm_trace·arcade 薄壳）

- **feat(llm_trace)［新模块 nexus.llm_trace］**: 通用 LLM 全量取证层——逐笔落盘 prompt/system/消息/响应/工具调用/账单/错误到 `{root}/{day}/{scope}.jsonl`；落盘根、scope 分桶字段名、体积帽、字段软帽、保留期全可 `configure`；images 不落正文（mime/字节/sha1 + 内容寻址 blob）、错误独立 `.err.jsonl` 永不丢、超体积帽滚动分片 `.prev`、`sweep/sweep_async` 保留期清扫、写入 fail-open。公开面：`configure/set_scope/trace_scope/set_attempt/set_stage/trace_stage/image_meta/record/tail_lines/read_traces/sweep/sweep_async`。
- **refactor(arcade)［薄壳保面］**: arcade `arcade_app.infra.llm_trace`（328 行存储核心）→ 薄壳，核心单源 nexus.llm_trace；保留 `settings.TRACE_DIR` 落盘根 + `gid` 分桶语义 + `_dir/MAX_FILE_BYTES/FIELD_CAP_CHARS/RETENTION_DAYS` 测试钩子（调用前 `_sync()` 下发），四出口（JSON/文本/视觉/委派）与 entry 形状零变化。
- 守底: nexus `tests/test_llm_trace.py` 7 例（record/read·scope 分桶与文件·error 独立文件·tail·image 不落载荷·超帽滚动·sweep）+ arcade `test_r107_llm_trace` 7 例全绿；**arcade 全量 2137 绿零回归**；prompt-face 快照受控重生成（仅撤 llm_trace 字符串指纹条目）。

## [1.270.0] - 2026-12-21

### 通用持久化原语收归（r348·nexus.storage·arcade atomic_io/jsonl_store 换核）

- **feat(storage)［新模块 nexus.storage］**: 新增跨仓横切持久化原语四名——`atomic_write_text(path, text)`、`atomic_write_bytes(path, data)`（`_atomic_write` 共用 tmp+os.replace，进程被杀不留半截文件）、`read_jsonl(path, tail=None)`（尾行读取·坏行/空行跳过·tail 按原始行截断与旧 `read_rows` 语义逐字节一致）、`write_jsonl(path, rows)`（整库原子回写）。零业务语义，直接 import 消费，禁再手搓 tmp+os.replace。
- **chore(deps)［依赖基线回灌］**: 本仓 pyproject 声明对齐 `python-deps.json` 唯一事实源（fastapi 0.168.1/pydantic 2.14.4/pydantic-settings 2.16.4/sqlalchemy[asyncio] 2.1.10/httpx 0.29.0/pyjwt 2.15.1/python-multipart 0.0.34/pyyaml 6.0.5/croniter 8.0.0/loguru 0.8.0）+ ironman-llm==0.83.1（managed_deps 平台规范）+ requires-python>=3.11（fastapi 0.168.1 硬门槛）；修复 r348 基线推新后本仓 pyproject 未回灌导致的提交门禁硬阻断。
- **refactor(arcade)［薄壳保面·行为单源］**: arcade `arcade_app.infra.atomic_io`（29 行 tmp+replace 实现）与 `arcade_app.infra.jsonl_store`（34 行读写核）改为 nexus.storage 的显式 re-export 薄壳，`atomic_write_text` / `read_rows` / `save_rows` 三名 import 面与行为零变化；4 处 atomic 消费方（exemplar_lib/eval_cases/elite_lib/jsonl_store）与 3 处 jsonl 消费方（crystallize/dreaming/failure_memory）零改动。
- 守底：`tests/test_storage.py`（文本/字节原子写回环·JSONL 读写回环·尾行+坏行+空行跳过·缺失文件空表·成功不残留 tmp）+ `tests/test_version_single_source.py`（pyproject==CHANGELOG 顶段版本）。包根 `_REEXPORTS` 金集未动（storage 走子模块面，不占钉面，`test_init_reexport_progressive` 绿）。

## [1.269.0] - 2026-12-21

### 判官维度健康原语晋升（arcade r204·恒定装饰分体检通用化）

- **feat(judge_health)［新模块 nexus.judge_health］**: 零 LLM 纯函数三件套自 arcade `services/judge_health.py` 晋升——`dimension_histogram`（逐维取值直方图，bool/非 int 脏值跳过）、`degenerate_dimensions`（任一单桶占比 ≥ `dominant_share` 默认 0.80 即退化，reason 区分恒定/近恒定满分/近满分偏置/近恒定偏置(n)/近恒定零分，阈值与 `max_score` 全关键字参数可覆盖）、`dimension_discrimination`（distinct/mean/var + 行内 `_failed` 标记算通过-失败均值差 delta，低方差或单取值且样本够 `flat=True` 指认死维）。适用面=任意「多维多档 0-N 评分」判官（arcade 七维游戏评审生产实证：3D polish n=33 分布 {0:3,1:29,2:1}、88% 挤 1、通过-失败 delta 0.16 但 flat=True 的真死维；smartCode arch_judge 五维为第二消费者）。
- **refactor(arcade)［薄壳保面］**: `arcade_app.services.judge_health` 改为从本模块显式 re-export 的薄壳，`perf_stats`/`test_r202`/`test_r203` 导入面与行为零变化；arcade 侧阈值口径与生产解读留业务层。
- 守底：`tests/test_judge_health.py` +13（直方图计数/脏值跳过/恒定/中档偏置/近零/近满分/样本不足/自定义阈值与 max_score/死维与活维区分度/通过-失败 delta/缺 `_failed` 时 delta=None）；arcade 侧 r202/r203/r204 全套回归绿。

## [1.268.0] - 2026-12-15

### 认证底座 PyJWT 换核+停维护库退役（r347·CVE-2026-120459 面收敛）

- **refactor(auth)［python-jose 退役·换核 PyJWT 2.15.0］**: `python-jose[cryptography]>=3.5.0`→`pyjwt>=2.15.0`（版本与 python-deps.json pyjwt 条目对齐）——判据：PyPI 3.5.0 即末版（2025-05-28 后零发布=停维护无修复版）+NVD CVE-2026-120459（2026-11-02：≤3.5.0 HMACKey 接受零长度 secret，HS 校验密钥解析为空时可伪造任意 claims JWT；本机探针实锤 jose 对空 secret 伪造 token 签发+验签双 ACCEPTED，PyJWT 2.15 `prepare_key` 库层 `InvalidKeyError` 直接拒绝）。三文件 9 处消费换核：`middleware_auth`（JWKS 主链 `jose_jwk.construct`→`jwt.PyJWK`·RS256+kid 轮换刷新链行为保真）、`uc_sdk/auth_verify`（`try: from jose import JWTError except ImportError` fallback 语义变质点→顶部 `from jwt.exceptions import InvalidTokenError as JWTError` 名字保留兼容·三层验证调度/JWKS 拉取形态零改动）、`aigc`（KlingClient 签发·encode 同签名双库字节级相等实测）。**decode 显式 `options={"verify_iat": False}`** 对齐 jose 旧行为（PyJWT 默认校验 iat，五节点时钟漂移下 iat 未来 token 会从可过变间歇 401；exp 严格性不变宽）。互验探针 10 项全 PASS（jose 铸×PyJWT 验双向 HS/RS/JWKS PyJWK dict/verify_exp options/无 exp 无 aud 契约）。
- **refactor(surface)［jwt_utils 退役·两名撤出包根］**: `nexus.jwt_utils` 模块删除（`sign_jwt`/`verify_jwt` 包根公开面全舰队 rg 零消费实证+HS 路径零空 secret 防护死面；r240 两仪协议撤面仪式）——`__init__._REEXPORTS` 撤两名+`test_init_reexport_progressive._GOLDEN` 同步。JWT 签发需求指向 PyJWT 直用。
- **feat(resilience)［熔断背压契约结构化］**: `CircuitBreakerOpenError` 加 `retry_after` 属性（OPEN raise 处携带 recovery_timeout 秒数），`circuit_backpressure._parse_cooldown` 属性优先+字符串正则兜底（旧消息形态兼容零破坏）。
- **feat(llm)［退避 jitter 灰度旋钮］**: `with_llm_retry` 新增可选 `backoff_jitter` 参数（默认 0.0=off 零行为变化；>0 时退避±抖动防雷惊群灰度开启；`Retry-After` 权威路径刻意不加抖动尊重上游限流语义）。
- 守底：tests/test_jwt_pyjwt_migration.py +8（HS/RS/service sub/iat 对齐/exp 严格/空 secret 双 guard/畸形 token/PyJWT 库层空 key 拒绝/Kling 签发回环互验）+test_deep_reliability_r42.py +2（jitter 默认 off 精确线性/非零带内抖动）；既有 6 测试文件 jose 铸 token×PyJWT 验=跨库互验资产保留（python-deps.json 保证环境在位，UC 换核后改纯内部铸）。全量 1978 例 1976 绿（2 红甄别：REL 撤名登记自愈+probe_extras 并行存量归其收口）。

## [1.267.0] - 2026-12-15

### 探针值检查插槽标准件收归（r345·census 观测值检查构造器族补完）

- **feat(probe_extras)［新面登记 make_census_value_check］**: `nexus.probe_extras.make_census_value_check()`——探针第五问之外 value_check 插槽的标准实现构造器（观测 ironman census rollup 快照可读性，observation mode 三态信封 ok/skipped/fail+latency+detail+evidence 键保真），probe_extras 构造器族第五件（watermark/memory_anchor/backup_freshness/deps_drift 之后补齐）。直替退役 gezhi+nexus-agent 两仓 28 行逐字克隆（dup_block_scan 跨仓克隆出土）；懒 import ironman.census 形态保真，既有 monkeypatch 打点（源模块属性=sys.modules/ironman.census.census_rollup_snapshot）零迁移。
- **refactor(probe)［投递记账族实现分层·probe_ledger 新面登记］**: 投递记账族真身拆出 `nexus/probe_ledger.py` 7 名（record_send_outcome/last_send_outcome/merge_last_send_evidence/classify_jobs/jobs_health/SEND_STALE_S/JOB_FAILURES_FAIL），probe_extras 门面逐名转发+`__all__` 公开面零变化（消费面 4 仓懒 import 与 travelMate 源码契约测试零迁移）；400 行门拆分动机=make_census_value_check 入列后 probe_extras 424 行越限（census 收归副产拆分）。
- **refactor(auth)［撤面登记·归属 fb77a64 jwt→pyjwt 换核刀］**: 包根 `_REEXPORTS` 撤 `sign_jwt`/`verify_jwt` 两名（python-jose 停维护库换核 PyJWT 2.15.0·jwt_utils 退役），撤面随本 1.267.0 发版窗上产故登记于此段；登记归属=并行轮 fb77a64（r345 换核刀），本段代登记保门禁绿。

## [1.266.0] - 2026-12-15

### validator 消费面扩容（S296·重试环 D3 普查收官段）

- **feat(llm)［ask_json retry_temperature］**: `ask_json` 新增可选 `retry_temperature` 参数（仅 attempt>0 生效的重试档温度·首试永不降温）——语义契约失败常见于高温度随机性，重试降温求稳定输出。默认 None=重试沿用原 temperature，既有全舰队调用面零行为变化。validator 消费面扩容配套：LifeCompass `call_verified`（app/infra/llm_verified.py）全链收编本原语（pydantic ValidationError 精简 detail 回喂+温度降档+no_cache 自愈单源化），旧外层 attempt 环×strict_extract 双层叠算退役（最坏 wire 12→8·传输重试上收 llm.ask 内建 max_retries=3）。
- 守底：tests/test_ask_json.py +3（重试档生效/默认 None 温度不变/单次永不降温）=30 绿；消费仓区分性守底 5 例（回喂带 no_cache+全败 None+传输异常兜底+单次成功+纪律拼接）。

## [1.265.0] - 2026-12-15

### 原语演进双刀（S295·直替主轴演进增量段）

- **feat(llm)［ask_json validator 钩子］**: `ask_json` 新增可选 `validator` 参数（gate 之后语义务校验下沉原语层）——校验失败（抛异常）时错误消息回喂进重试 prompt（定向修正），attempt>0 同样 no_cache 绕缓存自愈；validator 返回值成为返回值（校验+规整合一，如 `validator=lambda p: Model(**p)`）。默认 None=零行为变化（全舰队既有调用面不受影响）。双需求直兑：resumeAI extractor schema 校验失败回补重试语义、MiaoBi feedback 环定性判留（编排 DSL 非手搓环）。
- **feat(bm_sdk)［save_explicit_memory 新面］**: `BeeMemorySDK.save_explicit_memory(content, user_id, app_name, tags)`——显式记忆通道（S176 /me/memories 端点）原文直记 explicit 轨：tags 原生落库（服务端 create_explicit_memory 直通）+exact/similar 幂等查重 deduped 回执在 data+user_id Query 委托（服务凭证 is_service 路径）。响应形态 APIResponse {code,message,data}，判 code==200。与 add_memory（/add agent 轨）分轨；解锁 xunji 手搓 httpx 链直替退役（顺带根治 xunji 端 success 键检查恒 falsy 的断链 bug）。
- 守底：tests/test_ask_json.py +5（validator 转换/回喂重试/全败 None/单次无重试/usage 账单对齐）；tests/test_bm_save_explicit.py +5（wire 契约/tags 省略/app_name 回退/信封形态/单例面）。27+23 绿零回归。

## [1.264.0] - 2026-12-15

### AIGC 供应商族协议收归（r343·P0① 红线销账）

- **feat(aigc)［新模块登记］**: `nexus.aigc` 六名公开面——`AigcError`/`AigcUnavailableError`（AIGC 供应商通用失败/未配置异常基类）/`AigcResult`（provider+model+cost_cents 信封）/`DashscopeClient`（通义万相文生图异步任务+CosyVoice TTS，收归自 PiYing 生产验证实现）/`KlingClient`（可灵 JWT HS256 鉴权+图生视频异步任务，python-jose 零新增依赖）/`poll_task_url`（异步任务式轮询骨架单源：status 提取/终态集/结果提取/间隔/超时全参数化，nexus.volc._poll_ark_task+PiYing wanx/kling 三副本收敛）。
- **refactor(volc)［异常搬家+新面登记］**: `VolcArkError`/`VolcArkUnavailableError` 定义迁 `nexus.aigc`（AigcError/AigcUnavailableError），`nexus.volc` 保留别名（类身份同一对象，voice_session except 链与 PiYing 别名链零改动；issubclass 契约 test_public_reexport_guard+test_aigc 双守底锁定）；`nexus.volc.__all__` 补 `VolcArkUnavailableError`（2→3 名，PiYing from-import 消费面声明化）；`VolcArkClient` 构造补 `transport` 测试缝（wanxiang 先例形态）；`_poll_ark_task` 换核 `poll_task_url`（Seedance 行为等价，文案「成功但无视频」→「成功但无结果」等价迁移）。

## [1.263.0] - 2026-12-14

### 公开面补齐（r342·r340 直替欠账矩阵首批清偿前置）

- **feat(surface)［discovery 新面登记］**: `nexus.discovery.__all__` 补 `resolve_service`（async 一行式解析：注册表→defaults 引导兜底；r340 勘察即推荐 P0 直替通道，本体早已在位仅缺声明面，业务仓 async 上下文直替全舰队服务地址写死 IP 的标准入口）。
- **feat(surface)［defaults 新面登记］**: `nexus.defaults.__all__` 补 `DEFAULT_MINIDEPLOY_BASE_URL`（miniDeploy master 基址单源常量，`http://10.100.0.1:8900`；业务仓手搓同值常量的单源化通道）。

## [1.262.0] - 2026-12-14

### 时效签名 token+键控锁双原语收归（r340）

- **feat(surface)［token_signing 新原语登记］**: 新模块 `nexus/token_signing.py` 4 名（mac_signature/sign_fields/verify_fields/token_expired）——HMAC-SHA256 截断+过期窗+常时比较+未来窗 clamp（旧四仓仅 piying 有 clamp，收归后经 future_clamp 补齐其余仓安全缺口）；payload 字节兼容律（fields 按 sep 连接+exp 以 sep 追加，永续变体 ttl=None），守底含 piying/arcade/wanxiang/shensi 四仓旧构造逐字节向量（test_token_signing 6 例）。
- **feat(surface)［KeyedLocks 新原语登记］**: 新模块 `nexus/utils/locks.py` 1 名（KeyedLocks）+`nexus.utils` 门面对称导出——键控互斥注册表：guard 锁正确创建（治七仓 check-then-set 竞态分叉）+slot() 引用计数安全驱逐（治键永不驱逐无界增长债，绝不驱逐被等待/持有的锁），守底 test_utils_locks 5 例。
- **feat(surface)［包根映射补 get_notify_client］**: `_REEXPORTS` 补 `"get_notify_client": "nexus.notify"`+金集 178→179 同步（r340 勘察实锤断链：memoria backup.py:51 `from nexus import get_notify_client` 走包根兜底恒 ModuleNotFoundError→AttributeError 被 except 吞=备份失守告警静默永久失效；其余仓全走规范 `from nexus.notify import` 形态不受影响）。
- **feat(surface)［mountain 声明面补新名］**: `nexus/mountain.py` `__all__` 2→4 名（MountainClient/get_mountain_client 正名族补声明，旧名 MoutainClient/get_moutain_client 三仓消费过渡期保留不变）。
- **chore(config)［死键清偿］**: `LoggingConfig.json_format` 删除（r340 勘察全工作区零读实锚：logging.py 只读 level/dir/console/retention_days 四键；pydantic extra=ignore 形态下业务 yaml 带此键亦零影响）。
- **chore(types)［Any 收敛一批］**: automation 域补真 RuleProtocol（base.py docstring 自陈 RuleProtocol 鸭子类型但无实型——`id: int` 最小面）+AutomationContext.rule/engine run_rule/run_now/ContextFactory 四位注解；lifecycle enforce_lifecycle_async session: Any→Session|AsyncSession；browser 四连 `**kwargs: Any`→`**kwargs: object`（仓内 object 范式对齐 repository/longtask）——纯注解零运行时变化；chatkit 系 Any 判留（r317 语义冻结面）。
- **refactor(signed_page)**: page_sig/verify_page_sig 内部委托 token_signing.mac_signature（公开面零变逐字节同构，消仓内第二份 HMAC 构造）。
- **fix(tests)**: test_memory_writeback_bee 存量红测转绿（r328 定谳存量：ironman BufferMemory 压缩报告位 `_last_report` 私有化后测试读旧公开名被 getattr 掩盖三轮——改走公开观测量 compaction_count（applied 时才自增）+消息数收缩断言）；tests 面 F401×7+F541×2 外科清偿；llm_policy F541 清偿。

## [1.261.0] - 2026-12-14

### middleware_base 兼容薄壳退役（r339·r338 遗留#2+#3 直兑·正名工程终局）

- **refactor(surface)［middleware_base 撤面登记］**: 退役 `nexus/middleware_base.py` 兼容薄壳，撤除 `nexus.middleware_base` 8 名（REQUEST_ID_HEADER/LoggingMiddleware/NotFoundCheckMiddleware/RequestIdMiddleware/SecurityHeadersMiddleware/StaticAssetsCacheMiddleware/TokenCache/setup_cors）——r338 三业务仓（adSmart/moutain/miniDeploy）换核 nexus.middleware 公开门面已部署确认；退役前双姿势零消费实证（s269 fleet gate 47 仓 OK+全工作区 rg 命中全为 build/产物/.venv 安装件/.v2c 临时目录非源码）。正路=nexus.middleware 门面或 nexus.middleware_core。
- **feat(surface)［middleware 门面补 REQUEST_ID_HEADER］**: 公开门面 `nexus.middleware` 补导出 `REQUEST_ID_HEADER`+`__all__` 登记——壳退役后门面对称承载 core 8 名（r338 挑刺#4 对称面原则同源）。
- **chore(instrument)**: audit_regressions 新增 RG13 指纹（`from nexus.middleware_base import|import nexus.middleware_base`，provable 档）防旧名复活；.v2c 临时目录入 SKIP_DIRS。
- **chore(instrument)**: s219 漂移基线死键 `nexus.middleware_base::TokenCache` 清偿（壳退役后 census 永不再产出该键，gate cleared 通道显影印证，非手工反推对账）。

## [1.260.0] - 2026-12-14

### middleware_base 正名 middleware_core+门面补 TokenCache（r338·r328 遗留#1 直兑）

- **refactor(middleware)**: `nexus/middleware_base.py` 改名 `nexus/middleware_core.py`（名实对齐：base 暗示基类实为核心集合件，对齐 llm_core 命名系）；旧路径留逐名显式转发薄壳（退役触发器=三业务仓换核确认后下轮退役）。
- **feat(surface)［middleware_core 声明面补齐登记］**: `nexus.middleware_core` 8 名（REQUEST_ID_HEADER/LoggingMiddleware/NotFoundCheckMiddleware/RequestIdMiddleware/SecurityHeadersMiddleware/StaticAssetsCacheMiddleware/TokenCache/setup_cors——原 `__all__` 仅 TokenCache 1 名，7 名事实公开面补声明）。
- **feat(surface)［middleware_base 薄壳声明面登记］**: `nexus.middleware_base` 8 名（REQUEST_ID_HEADER/LoggingMiddleware/NotFoundCheckMiddleware/RequestIdMiddleware/SecurityHeadersMiddleware/StaticAssetsCacheMiddleware/TokenCache/setup_cors——兼容壳逐名显式转发）。
- **feat(middleware)**: 公开门面 `nexus.middleware` 补 `TokenCache` 导出（真实跨仓需求在案=miniDeploy verify 缓存）+包根 `_REEXPORTS` 对称导出；仓内消费（fastapi_setup/middleware_auth/auth）换核 middleware_core；仓内 tests 消费面（test_trace_propagation import+MW_CLASSES 路径串）同步换核——薄壳退役零残雷。
- **feat(usage_ledger)**: `ensure_usage_ledger` 补 `__all__` 声明（promptGenius 真实消费在案，s219 gate 新增漂移 1 对 declare 清偿）。

## [1.259.2] - 2026-12-14

### 钉版随升 ironman-llm 0.75.2（r290 观测读数链贯通·census 断链修复+rollup 出口）

- 纯钉版随升：`ironman-llm==0.75.1`→`==0.75.2`（本仓零 API 破坏面）。

## [1.259.1] - 2026-12-14

### 钉版随升 ironman-llm 0.75.1（r336 PM 网关单源收口发版·S290 部署收口窗）

- 纯钉版随升：`ironman-llm==0.75.0`→`==0.75.1`（pm_gateway_url() 单源读取口+环回兜底；本仓零 API 破坏面）。#53⑤ 判例立即跟版不 SKIP。

## [1.259.0] - 2026-12-14

### 钉版随升 ironman-llm 0.75.0（r289 控制面一等 API+BudgetEnforcer 装配缝）

- **chore(deps)**: `ironman-llm==0.74.0`→`0.75.0`（ironman 0.75.0：RunControl pause/resume/cancel 一等原语+ReActAgent 步边界锚点（stop_reason="aborted" 预留位首兑现）+BudgetedExecutor 实例级预算闸装配缝（pre-check only·check-only 防双轨双记）——r332 控制面缺口 TOP5 ①②直承；本仓零 API 破坏面=纯钉版随升）。

## [1.258.0] - 2026-12-14

### untrusted 原语真身平移 ironman（r332 刀1 配套·AG5 兑现）

- **refactor(untrusted)**: `nexus/untrusted.py` 改为兼容壳——真身平移 `ironman/untrusted.py`（r332，agent loop 回注面在 ironman 侧消费 wrap 段，依赖方向 nexus→ironman 正位）；三符号旧导入路径零断链（现役消费=nexus/web_extract.py）。**钉版随升 ironman-llm==0.74.0**（on_after_tool 锚点+BaseTool.untrusted_output 声明位+census 三计数）。

## [1.257.0] - 2026-12-13

### S287 计量心跳读数原语——usage_heartbeat 双时区显式（r31 时区误诊防复发）

- **feat(usage_ledger)**: `usage_heartbeat(get_session, *, minutes=60)` 计量心跳读数——各 caller 最近落账时间戳（UTC+北京双时区显式输出）+N 分钟窗笔数+stale_minutes；判例固化：usage_ledger.created_at 为 UTC naive（TimeUtils.now_utc 写入），业务日志为 UTC+8，直接对比必差 8 小时（financialKG r31 据此误诊「落账静默停摆 11h P1」，S287 考古定谳=落账链全程健康，调用与落账同毫秒对账）。读面 raise 由调用方决策降级（首消费=financialKG probe /api/_internal/usage-heartbeat）。
- **tests**: test_usage_heartbeat.py 3 用例（fresh/stale caller 分型+空账本+非法窗参数）。

## [1.255.0] - 2026-12-12

### r328 代码质量业界对标——llm 横切装配单源化+质量读数仪表盘

- **refactor(llm)**: 新模块 `nexus.llm_runtime`（LLM 横切装配单源）——core/probes/stream 三链共用横切原语（计费 llm_meter/熔断 circuit_breaker/积分 credits/预算 llm_budget/档位 llm_config/报文 llm_helpers/遥测 llm_metrics/重试 llm_utils）此前由三链各自拉线（llm_core/llm_probes/llm_stream 同组 import×3，新横切原语接入须改三处），收敛为单源聚合门面（业界对标 httpx `_api.py` 薄聚合形态，深研底稿 middleware_research_2026-12-12 S5：starlette Middleware 容器组合/tenacity 策略正交）；纯 import 等价重构零行为变更，消费方命名空间 from-import 绑定保持（tests monkeypatch `nexus.llm_probes._preflight` 等 8 处 patch 面零改），单链专属件（run_guarded/PromptCache/resolve_namespace/record_llm_outcome/stream_chunks）留原链。
- **feat(surface)［llm_runtime 新面登记］**: `nexus.llm_runtime` 20 名（OutputMode/apply_output_discipline/canonicalize_task_type/charge/configure_ironman/convert_messages/credits_gateway_handled/effective_retries/extract_content/get_llm_circuit/get_logger/get_request_id/llm_provider_key/llm_telemetry/meter/preflight/record_usage/resolve_app_name/resolve_effective_budget/with_llm_retry）。
- **chore(quality)**: 根仓 `scripts/audit_quality_metrics.py` 质量读数仪表盘（prove-red 已证：机械拆分自陈探针注入 exit 1）+基线冻结 232 文件/33300 行/mechanical=2（llm_meter.py:1+llm_utils.py:3 存量自陈）——标尺七条与四维差距定谳见 middleware r328 台账。

## [1.254.0] - 2026-12-11

### r323 browserHub 链路健康刀——薄门面 render 补档+钉版随版

- **feat(browser)**: `nexus.browser` 补 `render` 方法（`BrowserHubClient.render`+模块级 `render`+`__all__` 补名）——r312 重建按「搜索面」决策只带回 snapshot/aria/extract 三方法，漏带 render 的在册消费方 arcade 两处函数内 lazy import（`arcade_app/infra/asset_gen.py:66` SVG 栅格化+`arcade_app/services/smoke_views.py:145` 封面合成），生产 nexus ≥1.250.0 上调用时 ImportError 被 fail-open 吞成静默降级（栅格化回落 Seedream/封面回落空，零报错）。服务端 render 端点在役（browserhub v1.py），本补档恢复消费链，arcade 仓零改动。契约测试 +3（payload 全字段/可选键省略/module alias）。
- **chore(deps)**: ironman-llm 钉版 0.69.0→0.70.0 对齐平台规范（0.70.0 已发版在产实锚）。

## [1.253.0] - 2026-12-10

### r317 chatkit 舰队聊天内核单源收归（r267 预设触发器兑现）+resilient 退役落盘收口+声明面补齐

- **feat(chatkit)**: 新模块 `nexus.chatkit`（18 文件 ~1257 行）——统一聊天内核（Handler/Middleware/Store/Transport/EventBus 五扩展点+会话 CRUD+SSE 流式）自 WisePath/challengePlanet/financialKG 三仓 vendor 冻结副本（r267 P0 恢复轮产物，12 天零分叉，除 docstring 仓名外逐字节一致）收归单源。r260 退役 nexus.chat 的普查前提已被 r267 证伪（三仓活 import 26 处，ugrep gitignore 机器陷阱），r267 明文挂触发器「舰队 chat 原语立项时单源收归退役」本轮兑现。守底 35 用例自 8a9cb85^ 恢复（tests/conftest.py 回补 chatkit fixture 段+4 守底测试改 nexus.chatkit 路径）。
- **feat(chatkit)**: 三仓 `app/chatkit/` 18 文件薄壳化直替（54 文件，每文件 2-3 行显式转发含 `_utcnow` 等下划线名），消费面（16 文件）与测试 patch 面路径保真零改动；三仓全量 pytest 308/230/466 全绿零回归（r267 基线 277/444/211 自然增长对表）。chatkit 语义冻结面维持，现代化仍归各业务线（薄壳=解耦缓冲）。
- **chore(resilient)［1.250.0 段登记动作的落盘收口］**: `nexus/resilient_llm.py` 本体+`tests/test_resilient_ask_accounting.py`+`tests/test_resilient_stream_guards.py` 实际删除落库（r311 9279c47 提交漏列三删除文件致 HEAD 僵尸：_REEXPORTS/金集/断言跟迁已进而文件本体未删）——全工作区精确名复核现态零业务消费（LifeCompass/goldenFish 命中均为 r311 换核后仓内同名薄壳）。
- **feat(surface)**: 声明面补齐 4 对（S219 gate 月频例行出土）——nexus.circuit_backpressure（`CircuitBackpressure`/`CircuitBackpressureSkip`，S275 原语 financialKG 薄壳在役消费）+nexus.llm_budget `DEFAULT_TEMPERATURE`（LifeCompass llm_guard 消费）+nexus.service_client `get_service_token`+nexus.discovery `resolve_cached`（moutain 消费）各补 `__all__`。
- **feat(surface)［chatkit 新面逐符号登记］**: `nexus.chatkit` 包根 11 名（ChatContext/ChatEngine/BaseChatHandler/ChatConversation/LocalChatStore/chat_router/CostMiddleware/HistoryMiddleware/RateLimitMiddleware/SafetyMiddleware/TitleMiddleware）+`nexus.chatkit.middleware` 包根 8 名（ChatMiddleware/BaseChatMiddleware/CostMiddleware/HistoryMiddleware/MemoryMiddleware/RateLimitMiddleware/SafetyMiddleware/TitleMiddleware）+nexus.circuit_backpressure `get_circuit_backpressure`+nexus.discovery（ServiceEndpoint/ServiceRegistry/normalize_name/reset_registry）+nexus.service_client（ServiceClient/get_service_client）；子模块级 `__all__` 18 文件全量落位（薄壳转发面语义）。
- **feat(surface)［chatkit 子模块级登记］**: events（ChatEventBus/Listener）+models（ChatBase/ChatMessage）+schemas（ConversationCreate/ConversationUpdate/MessageCreate）+transport（ChatTransport/SSETransport）+router（chat_router 与 _conv_out/_msg_out/_encode_cursor/_decode_cursor 下划线名=薄壳转发面）+middleware.cost `_estimate_tokens`+middleware.memory `_GUEST_IDS`——18 子模块 `__all__` 全量落位，三仓薄壳逐名显式转发（54 文件）。

## [1.250.0] - 2026-12-09

### r313 websearch 门面深化——content_size 全文开关+score/authority 质量信号契约

- **feat(web_search)**: `WebSearchService.search()/search_with_context()` 增 `content_size` 可选参（medium 摘要/high 正文，缺省不发=网关默认 medium 行为不变）；high 时网关侧 deepseek `need_content=true` 付全文价回全文（网关同窗修复 :305 全文丢弃）、volc `NeedContent=true`。
- **feat(web_search)**: `search_with_context()` 渲染 authority≥3 权威度标注（`[权威度3]` 徽标，deepseek authority 0-4 分级 ≥3 极权威）。
- **feat(web_search)**: `SpiderSearchResult` 增可选 `score`（rerank_score 0-3）/`authority`（0-4）属性——上游缺失不设属性（None≠0 语义，消费方 hasattr/is not None 判断），旧消费方零破坏。
- **test**: 门面守底 +2（content_size 进/缺省不进 body 双态断言+authority 徽标渲染+Spider 包装可选字段），r312 守底 9+新 2=11 绿。
- **feat(llm_policy)［r311 兑现登记·同窗并行在途］**: 包根 +3（`LLMCallPolicy`/`llm_guard`/`guarded_stream`，nexus.llm_policy 组合编排原语，litellm Router 对表后零重造守卫语义；tutorCrew/geniusStudent 双仓试点在产）；−3 退役（`resilient_ask`/`resilient_extract`/`resilient_stream`，nexus/resilient_llm.py 删除，gate+rg 双证零业务消费，s155 审计器 wired 基线 6→4 跟迁）。

## [1.249.0] - 2026-12-09

### r312 搜索供给栈扁平化——web_search/browser 双薄门面重建（S269 搜索面重建决策卡触发兑现）

- **feat(web_search)**: 重建 `nexus/web_search.py` 薄门面（r304 曾整模块退役，九仓消费悬空降级）——原 136+280 行委托链（ironman WebSearchTool→moutain suluseek→多引擎适配）收敛为单跳 httpx 直连 promptManager 网关 POST /web_search（网关侧持有 provider 编排：moutain 语料优先/豆包免费额度/DeepSeek/智谱兜底+缓存+配额+熔断）。契约保真：`WebSearchService.search/search_with_context/close`、`get_web_search_service` 单例、`SpiderSearchResult/SpiderSearchResponse`、`VALID_RECENCY_FILTERS`；recency 七值→四值降级（threeYears/fiveYears→oneYear，防静默丢时间过滤）；凭证收口 `get_promptmanager_config`（lion infra 注册表+PM_GATEWAY_API_KEY env 兜底）+并发首查单飞锁。
- **feat(browser)**: 重建 `nexus/browser.py` 薄门面（同窗 r304 退役，xunji evidence_shot 静默失效）——snapshot/aria/extract 三活端点（matrix/pdf 已随 browserhub r306 退役不再重建），寻址 discovery 注册表+UC service token，BrowserHubError 429 结构化退避面同构 r249 壳。
- **feat(exports)**: 包根 `_REEXPORTS` 恢复 3 名（SpiderSearchResponse/SpiderSearchResult/get_web_search_service→nexus.web_search），金集同步 +3；九仓（LifeCompass×3/resumeAI/WisePath/oneNote/goldenStock×3/goldenFish）+清单外三仓（tutorCrew/verseCraft/xunji）import 复原即真链复活，业务仓零改动零配置（凭证原语内单源）。
- **feat(surface)**: 模块公开面 +10 登记——nexus.browser（BrowserHubClient/get_browser_client/get_browserhub_base_url）+nexus.web_search（WebSearchService/VALID_RECENCY_FILTERS）+包根 3 名；llm_policy 4 名（LLMCallPolicy/llm_guard/guarded_stream/nexus.llm_policy 模块面）由 r311 同日兑现登记（见下）。
- **feat(llm_policy)［r311 兑现登记］**: `LLMCallPolicy`/`llm_guard`/`guarded_stream` 包根导出+`resilient_ask/resilient_extract/resilient_stream` 三名退役（nexus/resilient_llm.py 删除，全仓零业务消费 gate+rg 双证，s155 审计器 wired 基线 6→4 跟迁，thinking_cap_scan 死词清）——组合编排职责由 nexus.llm_policy 承接（tutorCrew/geniusStudent 双仓试点在产）。
- **test**: 门面守底 16（契约面/单飞/降级/429 退避/SSRF payload）。

## [1.248.0] - 2026-12-09

### r311 stack 组件参数通道+注册表化+splash 豁免缝

- **feat(setup)**: `setup_middleware` stack 条目支持 `(name, params)` 带组件参数形态（params 展开进组件构造，如 `("rate_limit", {"limit_response": fn})`——组件自身支持的 kwargs 全部可传）；`_mount_component` 13 分支 elif 链改 `{name: factory}` 注册表。
- **feat(setup)**: 新公开原语 `register_stack_component(name, factory)`+`MountContext`+`mount_component`/`register_builtin_factories`/`ComponentFactory`（nexus.stack_registry 机制模块）——业务自定义组件可插进 stack 序（内置名禁覆写，重复注册 fail-fast）。
- **feat(splash)**: `LoadingSplashMiddleware` 加 `exempt_paths` 参数（精确+前缀双匹配），SSR 面豁免不再需要业务子类。
- **test**: stack 逐字节等价守底+参数通道+注册缝守底。
- **注记**: 本段同时收纳工作树并行 WIP 的公开面（搜索面重建窗 11 名，归属其线随其收口回写）：nexus:SpiderSearchResponse/nexus:SpiderSearchResult/nexus:get_web_search_service/nexus.web_search:WebSearchService/nexus.browser:BrowserHubClient/nexus.browser:BrowserHubError/nexus.browser:aria/nexus.browser:extract/nexus.browser:get_browser_client/nexus.browser:get_browserhub_base_url/nexus.browser:snapshot。

## [1.247.0] - 2026-12-09

### r308 写死参数透传批（nexus 侧）+ 钉版随升

- **feat(params)**: ServiceClient 凭证 TTL/裕量/HTTP 超时三键+discovery 退避超时三键+bm_sdk 探针超时+流式空内容重试上限+memory 渲染链 header/footer 四层签名透传+vision 帽表 env JSON+three_d 重试上限+volc ARK 轮询双键+DATABASE__SQLITE_SYNCHRONOUS/CACHE_SIZE 入 DatabaseConfig（r307 遗留清池第二批，详 middleware rounds/r308.md）。
- **chore(deps)**: 钉版 ironman-llm==0.65.0（r308 九件 env 化发版）。
- **test**: 守底 +31（注入生效+漂移键不生效双断言形态），全量 1807 绿。


## [1.244.0] - 2026-12-08

### 独立债清偿：历史压缩 floor 保最新轮 + 技能正文/资源截断模型可见

- **fix(llm_optimizer)**: `compact_history` floor 语义改锚——最新轮组仍超预算时不再返回 `[]`（全弃历史），改为保留最新轮并按消息均衡截断，内容中带 `…[已省略中间N字]…` 可见标记；首条恒 user、token 门收敛守底。
- **fix(skills)**: `SkillRegistry` 正文 24K 硬帽与 `read_resource` 资源 24K 硬帽截断时在正文/资源末尾追加 `…[正文/资源已截断，原N字符]` 标记（长度仍守帽），不再只有 spec_findings/日志可见。
- **chore(deps)**: 钉版 ironman-llm==0.57.0（滑窗压缩 tombstone 发版）。
- **test**: `test_r149_prefix_stable_history` floor 用例改新语义 + `test_skills` 双帽标记守底。

## [1.243.0] - 2026-12-08

### r39 LLM 流式带图平权：stream_chat/stream_chat_events images 通道

- **feat(llm_stream)**: `stream_chat` / `stream_chat_events` 新增 `images` 形参并转发 `convert_messages`——与 `chat` 图通道同源（末条 user 尾部、文本前图后，永不进 system 前缀）；无图调用路径逐字节不变。消费实锚=nexus-agent 直聊/降级直答多模态流式（同轮修复生产 direct chat 全量「模型调用失败」）。
- **test**: test_llm_images_channel 新增 stream_chat 带图挂末条 user 守底；promptManager `NEXUS_LLM_SIGS` 冻结表同轮补 images（handoff/101 时序契约）。

## [1.242.1] - 2026-12-08

### S268 中间件死码普查族窗顺带刀：infra get_spider_config 死实现退役+get_spider_base_url 翻案保留

- **refactor(死实现·1 名)**: `nexus/infra.py` get_spider_config（非公开面，`__all__` 无涉）零消费退役——显式 40 仓 rg 词边界复核零命中；**get_spider_base_url 翻案保留**：goldenStock goldenstock_app/news/ingestion.py:138 懒 import 活消费实锚（S266「级联新死」判定系普查器漏判——消费自 10-29 5ee469a 即在树，S266 流式 census 未逮；教训=显式全仓 rg 补核列为死码窗第四仪）。
- 验证：pytest 全量 1749 passed 1 skipped 零红+REL 门 exit 0（公开面零变化）。

## [1.242.0] - 2026-12-08

### r304 公开面零消费死码批退役：四整模块级联退役+22 名撤导出+6 名死实现清除

- **refactor(退役·四整模块)**: `nexus/document_ocr`(234 行)/`nexus/web_search_providers`(280 行)/`nexus/web_search`(136 行)/`nexus/browser`(345 行) 整模块退役（≈995 行）——全工作区 39 仓逐名三仪甄别（词面倒排全文本+形态 rg+包根/兄弟模块/懒 import 字符串四盲区+goldenFish vendor 副本定性=build.sh 整包复制非消费）生产消费零实锚；级联定谳=web_search 仅存消费链 web_search.py→SearchRecency 随 web_search 死而断，四模块互为孤岛全死。专测陪葬同删×4（test_document_ocr/test_web_search_identity/test_s82_websearch_maxchars/test_browser，共 444 行）。包根 `_REEXPORTS` 摘 SpiderSearchResponse/SpiderSearchResult/get_web_search_service 三行+守底金集同步。goldenFish 绿色包 vendor 副本下次打包自动瘦身。
- **refactor(撤导出·22 名)**: 12 模块 `__all__` 摘名零消费公开面（council ERROR_KIND_EXCEPTION/image_ops TOKEN_PIXELS/lifecycle MODE_PURGE+TableReport+LifecycleReport+eligible_where/memory_common GUEST_IDS/memory_contract OverflowMode/memory_media 三常量/permissions ApiKeyDependencies+require_api_key/rag_quality citation_pattern/scheduler_gate 四名/skills SkillMetaView/vision DEFAULT_VISION_MODEL/vision_profiles VisionProfile+VisionPlan）——实现体保留（模块内消费实锚 int=1..11 逐名在案），仅公开导出面收缩防误消费；audit_dead_code --init-contract 绑定面 174=__all__ 174 零幽灵零影子。
- **refactor(死实现·6 名)**: infra TimeoutConfig+LlmQuotaConfig 两类+get_timeout_config+get_llm_quota_config 两工厂（ext 命中定性=build/lib 副本噪音）+file_lifecycle PRIMITIVE_VERSION+three_d POLL_INTERVAL_MIN 零引用死实现删除。
- 级联新死登记（不删留下一轮）：infra get_spider_config/get_spider_base_url（唯一消费者 web_search.py 随批退役）。
- 移除公开面全清单（REL 门登记）：document_ocr 九名 DocumentReader/MIN_TEXT_CHARS/OcrEngine/OcrResult/RapidOcrEngine/TesseractEngine/VlmOcrEngine/get_document_reader/get_engine；web_search_providers 十四名 ContentSize/SearchRecency/ProviderSearchItem/ProviderSearchIntent/ProviderSearchResponse/SearchConfig/SearchProvider/ZhipuSearchProvider/TavilySearchProvider/SerpAPISearchProvider/register_provider/get_provider/list_providers/auto_register_providers；web_search 四名 WebSearchService/SpiderSearchResponse/SpiderSearchResult/get_web_search_service；撤导出二十二名 council:ERROR_KIND_EXCEPTION、image_ops:TOKEN_PIXELS、lifecycle:MODE_PURGE+lifecycle:TableReport+lifecycle:LifecycleReport+lifecycle:eligible_where、memory_common:GUEST_IDS、memory_contract:OverflowMode、memory_media:IMAGE_MEMORY_PREFIX+memory_media:DEFAULT_IMAGE_PROMPT+memory_media:MEDIA_SYSTEM_PROMPT、permissions:ApiKeyDependencies+permissions:require_api_key、rag_quality:citation_pattern、scheduler_gate:MODE_AUTO+scheduler_gate:MODE_GATED+scheduler_gate:MODE_OFF+scheduler_gate:scheduler_enabled_flag、skills:SkillMetaView、vision:DEFAULT_VISION_MODEL、vision_profiles:VisionProfile+vision_profiles:VisionPlan、infra:get_llm_quota_config。
- 验证：pytest 串行全量绿（对账见报告）+ruff 本轮改动文件全 clean+init-contract exit 0。

## [1.241.0] - 2026-12-08

### r303 SQLite PRAGMA 装配族跨仓收归：nexus.sqlite_pragmas 原语+database 换核

- **feat(sqlite_pragmas)**: 新模块 `nexus.sqlite_pragmas` 两公开函数（`__all__` 登记）——`install_sqlite_pragmas(connection, *, journal_mode="WAL", busy_timeout_ms=5000, synchronous=None, foreign_keys=None, wal_autocheckpoint=None, cache_size=None, temp_store=None, mmap_size=None)`（dbapi 连接级 pragma 逐条安装，cursor finally 关闭；对 sqlite3.Connection 与 aiosqlite AsyncAdapt 适配连接均工作）+`register_sqlite_pragmas(engine, **options)`（引擎 connect 事件注册；AsyncEngine 自动转 sync_engine；非 sqlite dialect 注册即 no-op）。消费实锚=18 仓手搓 PRAGMA 装配族直替（codeBlock/aiPet/sentinel/beeMemory/lyra/nexus-agent/tutorCrew/geniusStudent/travelMate/promptManager/oneNote/miniDeploy/moutain/userFeedback/WisePath/lion/goldenStock/resumeAI，逐仓参数显式保真）。
- **refactor(database)**: `DatabaseManager._register_sqlite_pragma` 五件套硬编码换核调 `register_sqlite_pragmas`（synchronous/cache_size/foreign_keys 显式传参保真，journal_mode/busy_timeout 走默认档）——既有守底 test_database_sqlite_pragma 两用例零改全绿=行为等价实证。
- 守底：test_sqlite_pragmas.py ×7（默认档/None 逐条禁用/定制参数全保真/sync engine 每连接/AsyncEngine 直挂防呆/非 sqlite dialect no-op/cursor 异常关闭）+test_database_sqlite_pragma.py ×2 回归绿。
- 钉版 ironman-llm==0.55.0 随版（0.55.0 加固窗已发，r302 0.54.0 钉滞后清偿）。


## [1.240.0] - 2026-12-07

### r302 公共面声明面收口批：S219 gate 14 对 declare 清偿+voice 私有面公开化

- **feat(judge)**: 新声明面 `__all__ = ["NO_CROSS_FAMILY_NOTE", "resolve_judge_model"]`（MiaoBi judge_model.py:4 跨仓消费实锚）。
- **feat(user_auth)**: `__all__` 补 `UserAuthDeps`（oneNote dependencies.py:8 跨仓消费实锚）。
- **feat(web_extract)**: `__all__` 补 `resolve_and_check`（goldenFish/resumeAI/smartCode/yiwei 四仓消费实锚，均与 WebExtractError 同行 import）。
- **feat(utils.retry)**: 新声明面 `__all__ = ["is_sqlite_locked_error"]`（financialKG/promptGenius 消费实锚，r295 谓词直替面）。
- **feat(utils.time)**: 新声明面 `__all__ = ["iso_utc"]`（beeMemory/miniDeploy/usercenter 三仓薄壳消费实锚，r298 iso_utc 刀消费面）。
- **feat(feature_flags)**: 新声明面 `__all__ = ["reset_feature_flags"]`（nexus-agent tests/test_s256_memory_tail.py 测试消费实锚）。
- **feat(voice)**: 新公开名 `transcribe_upload`（`= _transcribe_upload` 类级绑定别名，函数本为复用设计）+声明面——arcade main.py:25 私有面错血直呼（`import _transcribe_upload as transcribe_upload`）正路直替，arcade 同轮一行换核。
- 钉版 ironman-llm==0.54.0 随版。

## [1.239.0] - 2026-12-07

### r298 中间件面架构评审修复批：通道原语化+包内重复合并+时间序列化单源

- **feat(channels)**: 新公开原语 `deliver_webhook(url, payload, *, headers=None, timeout=10.0, success_threshold=300) -> bool`（`nexus.channels.webhook`，__all__ 已登记）——外向 webhook HTTP 投递单点（发送+成功判定+异常吞错+日志四合一）；`WebhookChannel.send` 内部委托同函数（payload 构造与行为逐字不变）。消费实锚=moutain WebhookChannel 换核薄壳（r247 活账「notifyCenter 通用 webhook 渠道」兑现，成功阈值语义差异 <400 vs <300 以 success_threshold 参数显式保真）。
- **feat(time)**: 新公开函数 `iso_utc(value: datetime | None) -> str | None`（`nexus.utils.time`）——naive UTC 库时间→带时区后缀 ISO 串的 API 出口序列化单点（教训#81/#120 语义）；usercenter/miniDeploy/beeMemory 三仓逐字等价三胞胎退役为 re-export 薄壳。
- **refactor(browser)**: `BrowserClient._post` 26 行与 `_send` 近逐字双份合并——`_post` 委托 `_send("POST",...)`（`_send` 为严格超集，唯一差异 client.post vs client.request），429 busy 解析/错误包装逐字保留。
- **docs(discovery)**: 模块 docstring 解析链勘误——本模块两层（注册表→引导表），env 显式覆盖与 Lion infra 遗留层在 nexus.infra 四层链（handoff/17 契约本就两模块分写，docstring 错挂）；代码零变化。
- 守底：test_channels_webhook.py ×7（默认阈值向后兼容/headers 传递/threshold=400/异常吞错/WebhookChannel 六键 payload 逐字/缺 URL 跳过）+ test_time_utils.py ×3（iso_utc None 透传/naive 打 UTC 标/aware 保真）。

## [1.238.1] - 2026-12-07

### chore(deps): ironman-llm pin 升钉 0.52.0→0.53.0（S263 trace 持久化窗收尾欠账清偿）

- S263 已将 ironman 发至 0c14918@0.53.0（本地+服务器树同 commit），nexus pin 未随——usercenter update-code 依赖门实测阻断「ironman=0.52.0(应 0.53.0)」。additive 升钉零行为变更面（r172 刀2 同构判例）。

## [1.238.0] - 2026-12-07

### sentinel r20 信号真值轮：探针判定三雷根治（假信号洪水让晨报行脱敏 14 天）

- **fix(probe_checks)**: `probe_scheduler` gate 拒绝态判定不再依赖 `running` 属性——CronScheduler 无 `running` 属性，gated+env 未设的仓（生产实锚=suki 7 天恒 fail）恒走 `_standard_scheduler_check`，`ensure_alive` 在 task=None+gate 拒绝时返回 False 被读成 `alive=True`、`last_tick_at=None` 判 fail。修复=gate 在场且拒绝且 running 非显式 True → skipped「scheduler_gate_refused」（原语义上移单源，三仓样板形态保持）。`_active_scheduler_check` 的 `running` 按协议是方法（`ActiveSchedulerLike.running()`），`bool(bound_method)` 恒真（gezhi `_ApsAdapter` 按协议实现→调度器停机也报 running=True）——修复=callable 调用、属性形态兼容。
- **fix(probe_extras)**: `make_deps_drift_check` 环境标记（PEP 508）感知——`colorama; sys_platform == "win32"` 在 Linux/macOS 本就不装，被当硬依赖比成 missing（生产实锚=goldenFish 7 天恒 fail「2 missing deps」）。修复=marker 经 `packaging.markers.Marker.evaluate()` 评估，不适用当前平台的条件依赖不参与比对、入 `evidence.excluded_by_marker` 留痕；marker 语法解析失败保守参与比对（维持旧语义）。
- **test**: tests/test_business_probe.py +2（CronScheduler 形态 gate 拒绝 skipped 守底/running 方法形态 False→fail）+tests/test_probe_extras.py +2（marker 平台排除+当前平台仍比对）。probe 组 57 绿。

## [1.237.0] - 2026-12-07

### r297 中间件重构轮：Lion 引导地址消费端单源收口（r296 判留④直兑）

- **feat(lion_sdk)**: `lion_base_url(default="http://localhost:9527")` 读取原语（`nexus/lion_sdk/client.py`）+`LION_BASE_URL_DEFAULT` 常量——Lion 引导地址唯一读取入口：进程 env 嵌套键 `LION__BASE_URL` 优先（平台注入面恒注），缺席回 default；平键 `LION_BASE_URL` 不再被业务配置面散布消费。`fetch_llm_config` 内部换核消费本原语（包内双轨消除）。消费直替=LifeCompass/travelMate/verseCraft（yaml_get 模板族）/challengePlanet（edge-01:9527 写死 fallback 退役）/geniusStudent/goldenFish（Field default_factory）/adSmart（两处运行时读，default="" 空串禁用语义保真）/aiPet（手搓 env 覆写读法收口）。
- **fix(codeblock)**: `from_yaml` 以 `resolve_env=False` 取 yaml 后将 `${LION_BASE_URL:-...}` 模板字面量直接传 `fetch_llm_config(base_url=...)`——连接恒败（模板串非法 URL）被异常吞成 None 静默走本地 llm 段。修复=base_url 不传走原语嵌套读法；`Settings.LION_BASE_URL` 死字段对（零消费实锚）随刀退役，yaml lion 段 namespace 纯字面量保留读取。
- **chore(moutain)**: `Settings.LION_BASE_URL` 死字段退役（全仓唯一命中=config.py 定义行，tests/yaml/getattr 动态三证零消费）。
- **test**: tests/test_lion_fetch.py +5 守底（嵌套优先/default 形参/空串视同缺席/平键永不消费/fetch 换核路由实锚），lion 组 9→14 绿。

## [1.236.0] - 2026-12-07

### r295 中间件重构轮：原语对称面两刀（业务仓平行品直替供给）

- **feat(retry)**: `is_sqlite_locked_error` 谓词单源（`nexus/utils/retry.py`）+`SQLITE_LOCKED_MARKERS` 三元组（database is locked / database table is locked / database disk image is malformed，financialKG 生产在役语义收归）——供 `with_retry(retry_on=...)` 消费，`with_retry` 本体零改动零漂移。直替消费=promptGenius `BaseDAO._retry_on_lock`（手搓 busy 指数退避循环退役）+financialKG `maintenance_service._is_locked_error`（本地谓词退役）。
- **feat(cache)**: `MemoryCache.invalidate(prefix)` 前缀批量失效（`nexus/utils/cache.py`，返回清除条数，与 `SyncTTLCache.invalidate(prefix)` 命名与语义对称）——直替消费=lion `ConfigCache.invalidate_namespace` 内部换核（60 行 async TTL dict 手搓退役换 MemoryCache 单例）。
- **test**: tests/test_retry.py +8 断言（三 marker 命中/大小写不敏感/类型无关消息判定/with_retry 集成两态）+tests/test_utils_cache.py 新文件 5 用例（前缀隔离/零命中/过期条目/并发原子性/LRU 边界共存）。

## [1.235.0] - 2026-12-07

### r172 刀2：ironman-llm pin 升钉 0.52.0（消费链路打通·r171 六新参通道解锁）

- **chore(deps)**: `ironman-llm==0.51.0` → `==0.52.0`（pyproject.toml:21）。r171 六新参（SkillCatalog.catalog_description_chars/AgentConfig.prompt_format_error_limit/reflection_temperature/stagnation_window/DeepResearchAgent.plan_json_retries/AgentBus.queue_maxsize）自本版起对 nexus 依赖链可达；`spawn_react` 兼容缝（nexus/agent_harness.py extra_sections/config_overrides 全量透传）零改动零漂移——nexus 侧 additive 升钉，无行为变更面。宿主消费=灵犀 agent config 透传（nexus-agent 同批 r172 刀3）+gezhi stagnation_window(4) 判例（r172 刀5）。

## [1.234.0] - 2026-12-06

### r170 刀1a：streaming_gateway_executor 流式能力面（R161-1 铁律消费侧直兑供给）

- **feat(harness)**: `streaming_gateway_executor(app)`（nexus/harness_llm.py）——流式在役仓接 executor 必须暴露 `generate_stream`（R161-1 铁律：无该属性=base.py 落非流分支=TTFT 全量等待回归）。`__call__`=gateway_executor 同款闭包（身份门每调用复核+默认通道熔断+credits 经 facade 插桩在役）；`generate_stream`=熔断预检短路+流式委托 `_stream_engine`（函数级 import=credits 插桩 `_credits_stream_engine` 命中，preflight/计费不旁路）+outcome 记账对称（provider 失败记熔断/中性退出归还配额/成功回落入口键）。`gateway_executor` 零改动零漂移（裸函数无该属性，nexus 自身 agent_harness 维持非流式）。首接消费=gezhi ReAct 腿接线（r170 刀1b）。
- **test**: tests/test_r170_streaming_executor.py 8 断言（零漂移守底/属性面/流式 yield+成功记账/provider 失败记熔断/local 中性不连坐/取消中性归还/OPEN 短路零请求/身份门每调用复核）。

## [1.233.0] - 2026-12-06

### S256 B1 首接批：记忆面解耦原语 recall_payload/render_recall（宿主 user_tail 首接供给；ironman-llm pin 0.51.0 同批）

- **feat(memory)**: `recall_payload`（召回+分型日志直返 payload dict，失败/空/guest 统一 {}）+`render_recall`（渲染半段单源：围栏+readout 日志+预算）解耦原语——`recall_context` 改组合实现（签名/日志/行为三不变，test_s256_recall_payload 12 断言含组合等价对表）。消费=nexus-agent 旗开态原始 payload 交 SDK `build_memory_user_tail` 渲染单源（R162-1 宿主首接窗，supersede 头+fence 契约 7）。
- **chore(deps)**: ironman-llm pin 0.50.0→0.51.0 同批（r168 已发版实锚 fb73ebc+S255#3 SKIP 判据失效恢复门禁执法；S42 判例平台 sync-deps 安装，五节点装态已 0.51.0）。

## [1.231.0] - 2026-12-05

### r167 首接批：AgentHarness.spawn_react delegate_workers 透传（agent-as-tool 委派面宿主壳层；ironman-llm 0.50.0 同批）

- **feat(harness)**: `AgentHarness.spawn_react`+`delegate_workers: Mapping[str, SubAgent] | None = None` 可选形参透传 kernel（ironman 0.50.0 契约 48 SubagentTool 委派面宿主壳层）——None=零注册面（惰性默认，行为零漂移）；TYPE_CHECKING 注解零运行时依赖。pin ironman-llm==0.50.0 同批（双仓同批铁律）。首接消费=nexus-agent 灵犀环 flag 后挂（delegate_enabled 默认关）。
- **test**：harness 族 37 绿（薄壳透传零回归）。

## [1.230.0] - 2026-12-05

### S253 全舰队冷启动修复窗——register_backup_job deferred 首跑（PC1 直兑，详录 offpeak/rounds/2026-12-05-s253-coldstart-deferred-fix.md）

- **fix(backup) 冷启动 fleet-wide 病灶根修**：`register_backup_job` 旧形态注册后**立即同步首跑 `_job()`**（nexus/backup.py:312）——31/36 仓 lifespan 启动时同步执行「VACUUM INTO 备份+integrity+表行数对账」，master 23min 挂账=该范式×514M 大库放大（S252 census 定谳 fleet-wide 范式非孤例）。新参数 `first_run_delay_seconds: Optional[int] = 60`：默认 deferred——首跑经 APScheduler `next_run_time=now+60s` 由 scheduler 线程池执行，lifespan 注册点零阻塞（本地真 uvicorn 三段分层：immediate lifespan 段 318ms/50MB vs deferred 42ms·5.5ms/MB 线性读数档 out/s253/readings.md）；`None`=显式 opt-out 回 legacy 立即同步首跑（S169 F1「重启重置计时死循环」四仓 stale 26-49h 教训语义保留为 opt-in 形态，lessons #274 判据①新鲜度锚定重启时刻不变——deferred 仅延后 60s 执行，部署重启窗快照锚点语义保持）。31 业务仓经 BackupShim 单源零改动自动受益；wal_governance/backup_drill 两原语不动（本就只注册）。
- **test**：+4 守底 tests/test_backup_deferred_first_run.py（默认 deferred 零同步备份+next_run_time≈now+60s+显式 delay 透传+None 保留 legacy 立即语义含产物/行数断言）；test_backup_first_run.py 两用例显式传 None（legacy 契约显式化）；test_backup.py/test_backup_shim.py 三处 FakeScheduler 签名对齐真接口（**kwargs）+wires 断言补 next_run_time。全量 1712 passed+1 skip；mypy 6→6 零新增（全存量）；ruff 净；backup.py 358 行门内。
- **随版收编注记**：`nexus:create_three_d_router` 包根公开面随 24fdcbe（3D 能力收编中间件端点工厂）于本版首次放出登记。

## [1.229.0] - 2026-12-04

### r292 check-permission 降级缓存修正型（r289 遗留#1/R5 直兑，详录 docs/rounds/middleware/rounds/r292.md）

- **fix(permissions) 失败三态分类根治 False 冻结缺陷**：`user_has_permission` 旧形态在 SDK 异常路径把 `has=False` 写进缓存固化 30s（权限为 True 的用户在 UC 瞬断窗被误拒）——修正为三态：UC 正常应答（success=True）=确定性判定正/负均写缓存；UC success=False（token 失效类）=确定性负判定写缓存；仅 SDK 异常（网络/超时/5xx）=非确定性，禁写缓存且仅回退 stale 正值（负值不 stale，防暂态失败窗固化拒绝）。
- **feat(utils.cache) SyncTTLCache 双层存储 `stale_get`**：构造参数 `stale_ttl`（默认 None 不启用，get/set 行为零变化）；set 同步写 stale 层，`stale_get` 主层活值优先、miss 后读 stale 层（窗内过期旧值）；delete/pop/invalidate/clear/cleanup 两层同步；主层 get 过期删除不触碰 stale 层。
- **撤权窗声明（r289 R4）**：正常窗=PERM_CACHE_TTL（30s）；UC 故障窗内正值 stale 回退窗=PERM_CACHE_STALE_TTL（300s），撤权生效延迟上限即后者。
- **test**：+18 守底（TestSyncTTLCacheStale 10 条：禁用零扰动/窗内回退/超窗即删/get 过期不毁 stale 层/两层同步删除/容量独立；test_permissions_degraded_cache 8 条：三态分类/stale 正值回退/负值不固化/service 短路/无 sdk fail-closed）；全量 1704+1skip 绿（基线 1686+18 对账吻合）；mypy 7→7 零新增；ruff 净。

## [1.223.0] - 2026-12-03

### r155 熔断记账对称性——配额中性化+配额归还对称面（ironman 0.44.2 同批，详录 docs/rounds/harness/rounds/r155.md）

- **fix(instrument) 失败分类配额档**（刀①）：`_classify_failure` local 集扩入 `BudgetExceededError`+`CreditsInsufficientError`——配额/预算拒绝=调用方本地语义不再喂熔断（旧形态 credits 耗尽每笔必 raise→共享默认通道 5 连败 OPEN=全舰队通道瘫）；402 直连形态维持 provider 档=快速失败 shedding（pm 网关 account 级 402→trip_breaker+改道、池耗尽回 502 gateway_exhausted，网关路径 402 不可达）。prove-red：配额拒绝连败不 OPEN（旧码红）。
- **fix(instrument) 配额归还对称面**（刀②）：`_circuit_op`（ask 面）非 provider 失败补 `release_neutral`（r272 P1-1「五面对称唯一漏」判词与代码互斥收口）；`_wrapped_stream` 补 `except BaseException: release_neutral()+raise`——GeneratorExit（消费方 aclose/break 提前关闭）旧形态穿两 except 直出=HALF_OPEN 探测名额烧穿。prove-red：agen.aclose() 造红。
- **fix(llm_utils) is_retryable_error 配额特判**（刀⑥）：CreditsInsufficientError/BudgetExceededError→False（确定性语义；未知保守重试的白烧放大在配额面=S155 同族；A4.2 字符串匹配先例同形）。
- **refactor(harness_llm) `_execute` 私有导入收编**（刀③，r153 §29 ⑫ 兑现）：gateway_executor 迁 `ironman.execute` 公开缝（函数体属性查找门面=插桩换绑安全，ironman 0.44.2 契约 52）；测试桩面随迁 5 处+签名双参（lessons #284② 正例）。
- **refactor(400 行门禁随批拆分)**：`ironman_instrument.py` 427→308——facade credits 插桩族（`_instrument_facade_credits`/`_detect_vision_request`）拆至新模块 `nexus/ironman_credits_instrument.py`（re-export alias 保 tests/test_credits_facade 导入面）；`llm_utils.py` 405→350——元叙述判定族 `is_meta_narration` 拆至 `nexus/llm_meta_narration.py`（llm_json 拆分同款 re-export；nexus/__init__ 映射经属性解析不变）。行为零变化。
- **test**：1667 绿+1 skip（+6 守底 tests/test_r155_circuit_accounting_symmetry.py：分类×2/包装面×3/retry 特判；prove-red 双向）。

## [1.222.0] - 2026-12-03

### S240 禁裸SQL清偿——六运维机器模块收编 SQLAlchemy（详录 offpeak/rounds/2026-12-03-s240-rawsql-p1p2-closeout.md）

- **refactor(backup)**: `backup.py` VACUUM INTO/integrity_check/table_count 三原语引擎化（suki 判例⑤机器面专用一次性引擎·NullPool·AUTOCOMMIT）；backup API fallback 经 engine dbapi 缝保真（sqlite<3.27 兜底语义不变）；`table_count`/`latest_backup`/`restore_drill` 公共面零变更（lion 等仓 BackupShim 消费方无感）。
- **refactor(backup_drill)**: `_max_id` 引擎化；restore 演练对账语义不变。
- **refactor(metrics_store)**: 长活裸连接→NullPool 引擎池+schema ensure text() 化；窗口行/totals KV 语义逐字节等价。
- **refactor(wal_governance)**: checkpoint TRUNCATE 治理原语引擎化（busy_timeout 经 connect_args 传）；journal_mode/wal_checkpoint PRAGMA 读判不变。
- **refactor(lifecycle)**: 温表 TTL/冷归档执行器引擎化+`?` 位参→命名绑定参数化（cascade IN 子句 `:p0..` 化）；只读水位 `lifecycle_status` 走 `mode=ro` URI 引擎；`enforce_lifecycle_async` 签名不变。
- **refactor(cost_guard)**: 预算闸持久层引擎化；journal_mode/busy_timeout PRAGMA 挂 connect 事件监听（合规形态）；CRUD text() 命名参数；`CostGuard`/`get_cost_guard` 公共面零变更。
- 全部公共 API 零变更；pytest 1661 绿持平 1.221.0 基线；fallback 双 seam 测试随形改写（tests/test_backup.py）。


## [1.221.0] - 2026-12-03

### S239 异步运行时残面清偿收官（详录 offpeak/rounds/2026-12-03-s239-async-residual-clearance.md）

- **feat(utils)**: `SyncTTLCache` 补 dict 协议四 dunder（`__getitem__`/`__setitem__`/`__delitem__`/`__contains__`）——cachetools→SyncTTLCache 直替批调用点下标写法契约破裂根治（goldenStock r63 定谳同雷全舰队根治）；KeyError 语义对齐 dict·contains 尊重 TTL·守底 +6（tests/test_sync_primitives.py）。
- **fix(rate_limit)**: `_retry_after_sync` `get_event_loop().run_until_complete` → `asyncio.run` 正典迁移（3.12 弃用告警面清偿·threadpool 同步壳行为等价）。
- **fix(streaming)**: 吞取消元组混吞族 3 处拆分显式化（`_ws_stream_base`/`voice_session`/`_streaming_sse`——CancelledError 惯例吞独立分支·Exception 分支补 debug/warning 日志·s224 gate 锚登记更新）。

## [1.220.2] - 2026-12-02

- **chore(probe)**: LLM 探针缓存 TTL 600→3600s 降频——全舰队 deepseek-flash ping 每 10min→每小时（12-02 排查定谳处置）；本段为 12-02 发版漏立补档（当时公开面 diff 零新增故无门禁拦截，补档对齐立档纪律）。

## [1.220.1] - 2026-12-02

- **chore(deps)**：钉版 ironman-llm 0.44.0→0.44.1（r155 账本整体化：记账上收 LLM 唯一咽喉覆盖全家族；nexus 消费面零变更）。

## [1.220.0] - 2026-12-02

- **fix(harness)**：`nexus.harness.parse_action` 对非 dict 载荷抛 ValueError（"action payload must be object"）走 illegal 计数——旧形态 `data.get` AttributeError 越过 `except ValueError` 直接击穿 `run_tool_loop`，steps/history/LoopOutcome 全丢。守底 +2（parse 拒绝/循环归 illegal）。
- **chore(deps)**：钉版 ironman-llm 0.43.0→0.44.0（r154 运行账本 run_ledger，契约 51；nexus 消费面零变更）。

## [1.219.0] - 2026-12-01

- **chore(deps)**：钉版 ironman-llm 0.42.0→0.43.0（r153 查漏补缺第九轮随批——契约 9 checkpoint 逐家族+所有权/契约 48 工具参数 schema 校验门/契约 49 缓存命中记账归一/契约 50 session format_version/StopReason+format_errors/计价 abab6.5s-chat 键；nexus 侧零 API 变更消费面=纯钉版随批，详见 ironman r153 台账）。

## [1.218.0] - 2026-12-01

### r152 随版：ironman-llm 0.41.0→0.42.0 钉版 bump（详录 docs/rounds/harness/rounds/r152.md）

- **chore(deps) ironman-llm==0.42.0 钉版随批**：r152 查漏补缺第八轮整包——缝面 never-reject 收口（clone 入 try+BaseException 拍平+取消窗诊断捕获，ADR §5 never-reject 义务兑现）/planner 预算帽逃逸根治（budget 终态+跳过终答综合，舰队零消费半径 0）/reflect 双槽消费补齐（wire is_error/pin）/PRICING_TABLE 对表 pm 正典（cache 10×/2× 高估+doubao 1.25×+volc 点号键根治，ironman 侧预算帽估算下降=对齐网关真账）/isolated 冲突 fail-loud/vision mime 白名单自洽+优胜劣汰四件。nexus 消费面零改动（build_agent_harness/spawn 双族签名零变化，金样门 test_r260_kernel_equivalence 零漂移预期保持；1648 绿 1 skip 实测=ironman 0.42.0 editable 下零回归）。

## [1.217.0] - 2026-12-01

### r151 随行：D1 probe 档两层声明断层收口+ironman-llm 0.41.0 钉版（详录 docs/rounds/harness/rounds/r151.md）

- **fix(llm_budget) D1 probe 档登记**：TASK_NEUTRAL_VALUES 补 "probe"（带据注释）——nexus/llm_probes.py:87 探针链 task_type=probe 原走 unregistered warning 路径（TASK_KNOWN_VALUES 三集合均无），而网关 TASK_TYPE_THINKING_DISABLED 已含 probe 且注释声称「nexus llm_budget 已声明 thinking=False 的档」为假；登记后 canonicalize 零告警实测；网关注释「nexus 已声明 thinking=False 的档」对 probe 仍半句失真（probe 中性档无 thinking 声明，网关注入=唯一执法点）——promptManager 侧措辞降格挂账（终审 R6）。
- **chore(deps) ironman-llm 0.40.0→0.41.0 钉版随批**：r151 诚实化除雷整包（P0 打包雷 fastapi TYPE_CHECKING 化/缝面 timeout_s 消费/prompt 解析单咽喉+无 sink 契约缺口修复/禁 Any 归零/环境面诚实化——金样门 test_r260_kernel_equivalence 零漂移预期保持）。1.216.0 段欠账补记：r150 随行=ironman-llm==0.40.0 钉版 bump（金样门 5/5 零漂移）。

## [1.215.0] - 2026-12-01


### r149 B1 首接随行：薄壳激活件+K-01 前缀稳定裁剪+零消费退役（完整陪审团修后放行 R1-R11）

- **feat(harness) 薄壳激活件**（B1 首接随行，契约 21/23 透传缝补齐）：`build_agent_harness`/`AgentHarness.__init__` 增 `overflow=`（truncate|fail_query，直达 ContextAssembler；fail_query=装配尽力后仍超预算抛 BudgetExceededError 拒答）与 `memory_placement=`（system|user_tail，直达 kernel）；`spawn_react`/`spawn_super` 签名与 ironman 0.39.0 kernel 对齐（补回 `inject_memory` 形参+透传 `hooks`/`config_overrides`，kernel 域键 deny 由 ironman 契约 42 承载）。二参默认+旗读行为不变=逐字节零漂移（金样门 test_r260_kernel_equivalence 保持绿）。SUMMARY 激活形态=summarizer 传 `StructuredSummarizer(llm_call=summary_llm_from_gateway(app))`。
- **fix(llm_optimizer) compact_history 前缀稳定裁剪**（K-01，r280 实锚「相邻轮公共前缀 0/12 行」根修）：追加式保留至超限；超限边界=量子对齐（q=max(2, max_turns//2)，head=q·floor((n-max_turns)/q)）——未超 max_turns 区间逐字节零 miss，饱和区 miss 频率每 q 轮一次（cap6→每 3 轮/cap8→每 4 轮；旧形态每轮必 miss=DeepSeek 前缀缓存恒全 miss）；软帽过冲有界（≤max_turns+q-1 轮）；token 门兜底砍半收敛；floor=单轮组仍超预算返回 []（对齐旧语义）；首条恒 user 行（旧 docstring 声称未实现，本版实现）。**行为变更声明（R2）**：nexus-agent >6 轮未超预算历史保留量扩张（软帽）；resumeAI（max_turns=8）饱和区轮数 ≤11。消费面=nexus-agent 两处+resumeAI chat engine（升级指南含扩散条目）。
- **docs(llm_optimizer)**: estimate_tokens 口径豁免登记（F-7：与 ironman 契约 1 单源有意分叉——消费域=历史窗口相对量比较非预算判定，禁互相对齐）。
- **chore(优胜劣汰)**: `nexus.utils.periodic_background_tasks` 零消费退役（50 仓普查证齐+docstring 设想的健康检查/关停收尾从未接线；包根 re-export 映射+金集两仪协议过账 165→164）。
- 测试：1648 绿 1 skip（基线 1639 1 skip+r149+终审席守底净增 9）；K-01 prove-red（旧码 3 核心红：前缀稳定/头部漂移/孤儿行）；金样门零漂移绿。
- 公开面：`build_agent_harness`/`AgentHarness.__init__`/spawn 双族 additive 形参；移除 `periodic_background_tasks`（本段登记）。

## [1.213.0] - 2026-12-01

### S231 静态门收编+ironman 0.37.0 钉版

- 静态 lint 门 F401 断言挂载（tests/test_static_lint_gate.py 双断言·根仓原语单源 find_unused_imports）。
- 死 import 清偿 7 处：llm_utils 五处 `X as X` 兼容桥+business_probe probe_scheduler 桥补行级 noqa（消费方实锚=tests/test_llm_verify.py:9+utils/convert.py+suki app/api/probe.py——活桥非死码）；harness_llm.py CircuitBreakerOpenError 真死删名（异常传播不需 import）。
- ironman-llm 钉版 0.36.0→0.37.0（S231 resume/fork 配对修复+停滞观测指纹三元组，全舰队 ReAct 环受益）。
- 测试：1639 绿+门 2；零公开面变化。

## [1.212.0] - 2026-12-01

### r280 随版钉升级（nexus 侧零行为变化；ironman 0.36.0 harness 加固整包详录见 ironman CHANGELOG 0.36.0 段、docs/contracts.md §22 与 docs/rounds/middleware/rounds/r280.md）

- **chore(deps)**: ironman-llm==0.35.0→0.36.0（naming 尾锚+合法名恒等+wire 纯函数/as_finish_reason 公开归一面/请求锚点保活 context_rescue/溢出识别器扩大陆系厂商/Claude 多 system 合并/观测旁路守卫/停滞指纹规范化/handoff 截断嗅探/Message.from_response 回传 reasoning_content/RunCensus+tool_arguments_invalid；公开面纯新增+四处行为修正见 ironman CHANGELOG 0.36.0 段升级指南）；双仓同批 push 纪律（nexus 门禁动态读 ironman pyproject）
- **订正**: 1.211.0 段「1.210.0 发版后无段可登记」表述不准——vision 三名已由 e1826a5 登记在 1.210.0 段（r280 独立评审 R2 指出）

## [1.211.0] - 2026-12-01

### r279 随版钉升级（零行为变化；ironman 0.35.0 正确性收尾整包详录见 ironman docs/contracts.md §21 与 docs/rounds/middleware/rounds/r279.md）

- **feat(vision)**: vision_profiles 公开面补登记（并行窗 e1826a5 deepseek-flash 单图 1024 token 上限预处理：MODEL_VISION_TOKEN_CAPS/plan_for_model/token_cap_for 三名，1.210.0 发版后落地无段可登记，随本段补录）
- **chore(deps)**: ironman-llm==0.34.0→0.35.0（工具名 wire 合法化原语/retry 重放预算记账/lifecycle transient/executor 事件复活/四族停因档/clone 槽隔离/fork recheck 等 14 刀；公开面纯新增+四处行为修正见 ironman CHANGELOG 0.35.0 段升级指南）；双仓同批 push 纪律（nexus 门禁动态读 ironman pyproject）

## [1.210.0] - 2026-11-30

### S228 随版——ironman-llm 0.34.0 依赖钉升级（详录见 offpeak/rounds/2026-11-30-s228-ironman-exemption-buyout.md）
- **chore(deps)**: `ironman-llm==0.33.0` → `==0.34.0`（S228 类型豁免收编整包：62 文件 mypy 豁免全退役+真雷三件修复+_core.coerce 五原语+KernelMemoryBackend Protocol；消费面零 breaking——公开面纯新增 6 项见其 CHANGELOG 段）
- **quality**: mypy 全检 0 红维持；pytest 对照基线零新增红

### deepseek 视觉 token cap（多模态四坑整改）
- **feat(vision_profiles)**: 新增 `MODEL_VISION_TOKEN_CAPS`、`token_cap_for`、`plan_for_model`——deepseek-flash 单图上游 1024 token 上限驱动预处理 target 与 `vision_meta.est_image_tokens`；其余模型档位不变。

## [1.209.0] - 2026-11-30

### r278 deep_merge 撤面翻案重声明（S219 gate 漂移清偿）

- **fix(config)**: `deep_merge` 重回 `config.__all__` 声明面——1.207.0 撤面裁决前提证伪：S222 的「全工作区零跨仓 import」证据系根仓 grep 盲区（lessons #304 ugrep gitignore 机器陷阱），miniDeploy `app/core/config.py:25` 自 2026-10-01（a2a2d29）起活消费 `from nexus.config import deep_merge`；S219 对表器 gate 逮中「新增漂移未登记」（实为旧债出土）。声明面恢复=消费形态合法化，非新增能力。

## [1.208.0] - 2026-11-30

### S227 静态分析与分层执法整包·刀3（offpeak-40372da9，欠账补录）

- **feat**: PEP 561 类型化——`py.typed` marker+package-data 配置（nexus 库仓类型化门面，ironman-llm==0.33.0 随版）；刀1 F821 门挂载（nexus/scripts/tests 扫描面）。

## [1.207.0] - 2026-11-29

### S222 CF3 启动期配置预检显影原语（offpeak-58d8ed38·S221 供料 CF 族直兑）

- **feat(config)**: 新模块 `nexus.config.preflight` 公开面（5 名）：run_config_preflight / preflight_nexus_config / PreflightReport / PreflightFinding / ConfigPreflightError——对 Settings 构造输入面三态体检（missing required / extra unknown〔casefold 对齐 case_sensitive=False〕/ empty string 空串真值），每 finding warning 显影+summary 日志；fail_loud 可配门（默认 warn 不阻断启动，防 warn-only 假 enforce=门语义显式）；嵌套 section 一层递归（key 前缀 sub. 形态）。
- **feat(lifespan)**: create_standard_lifespan 启动期接线 preflight_nexus_config(fail_loud=False)——全舰队标准 lifespan 模板自动获得启动配置预检显影（试点=nexus-backend 自身，舰队扩散配方=业务仓 Settings 类传 run_config_preflight 自行体检，登记 backlog）。
- 对照正典：smartCode r32 启动预检+S221 census 面2「40/44 仓模板化零预检报告面」定谳收口。
- **chore(config) 优胜劣汰刀**: 撤 `deep_merge` 顶层导出（`__init__.py` `__all__` 去名）——A11 证据=全工作区 .py 扫描零跨仓 import（usercenter/hermes 命中均为同名自有私有实现）+四盲区过（REEXPORTS 无/import_module 无/懒 import 无/仓内业务层零消费）；真身 `nexus/config/loader.py:14` 与内部消费 `:55`（load_project_config merge 路径）保留零变化。

## [1.206.0] - 2026-11-29

### r277 LLM 公开 chat 面定名收口（r264 alias 退役窗翻案转正，详录见 ../docs/rounds/middleware/rounds/r277.md）

- **refactor(llm_core)**: 公开名 `chat` alias 转正——r264 退役窗前提证伪（业务仓 messages→str 消费在 ask 单条 str 与 chat_with_usage 账单 dict 之间无承载面，机械迁移产出血 `_chat` 私有面直呼 9 处/5 仓实锚）；转正后公开组合原语四面=ask/chat/chat_with_usage/chat_json，业务仓禁再直呼 `_chat`（docstring 契约面更新，零行为变更）。
- **test(conftest)**: anyio_backend 单 asyncio 后端钉死——trio 在场时 pytest-anyio 双后端参数化致收集数随环境漂移 ±119（[trio] 后缀），S195 根因清偿，收集数 1747→1623 同口径单源。
- **test(r264 守底)**: docstring 契约面从「alias 过渡退役」改「公开面转正」+patch 桩钉公开名纪律；业务仓 `_chat`→`chat` 直替面=oneNote/suki/codeBlock/verseCraft/nexus-agent/promptGenius 各自仓提交。


## [1.205.0] - 2026-11-29

### r276 媒体二进制基建原语下沉（详录见 ../docs/rounds/middleware/rounds/r276.md；r247 挂账直兑）

- **feat(media)**: 新模块 `nexus.media_ffmpeg` 公开面（11 名，消费=piying/yiwei 三仓直替，业务仓走子模块形态不钉包根）：
  - `nexus.media_ffmpeg`: MediaQualityEvents, MediaToolError, bin_has, probe_duration_s, probe_duration_s_sync, probe_format_tags, probe_media_quality, resolve_ffmpeg_exe, resolve_ffprobe_exe, resolve_imageio_ffmpeg_exe, run_media_bin
  - 收归面=四种二进制解析形态并存（imageio/系统 which/PATH 裸名三态 × 三仓）+子进程执行错误信封+时长探测（ffprobe 优先·Duration 正则回退）+质检事件解析（blackdetect/freezedetect/silencedetect）+format_tags 元数据读；合成编排（ass 烧录/ducking/双通道）业务性强留 piying（r247 判词）
- **refactor(media_tts)**: `_ffmpeg_exe` 委托 `media_ffmpeg.resolve_ffmpeg_exe`（公开 API/空 pcm 守卫/`_synthesize_pcm` patch 面零变化）


## [1.204.0] - 2026-11-29

### r275 公开面声明面收口+REL 门禁落位（详录见 ../docs/rounds/middleware/rounds/r275.md；版本号顺延注记：1.203.0 已由并行批 f7760d3〔r145 EE2 统计原语 nexus.stats〕随批占用，其面登记归该版窗）

- **feat(surface)**: 态二漂移声明面收口——44 个文件模块补/扩 `__all__`（88 名，消费证据=根仓 out/s219/census.json 归一化+文件模块扩面后 114 对→声明后 21 对；ironman 侧 5 名见其仓 CHANGELOG [0.32.0]）：
  - `nexus.api_decorators`: preserve_resolved_signature
  - `nexus.audit`: log_audit
  - `nexus.auth`: get_auth_deps, get_current_user_full_normalized
  - `nexus.backup`: backup_cli, table_count
  - `nexus.backup_shim`: BackupShim
  - `nexus.business_probe`: LLM_TIMEOUT_S, PROBE_TABLE, SCHED_TICK_MAX_AGE_S
  - `nexus.clarify`: ClarifyOption, ClarifyQuestion, question
  - `nexus.context`: get_user_id, set_request_context
  - `nexus.cost_guard`: BudgetPeriod
  - `nexus.credits_tiers`: DEFAULT_LITE_FACTOR, DEFAULT_PREMIUM_FACTOR
  - `nexus.crontab`: CronScheduler, next_run_at
  - `nexus.defaults`: BOOTSTRAP_SERVICE_URLS
  - `nexus.discovery`: get_registry
  - `nexus.errors`: ContentFilterError, DatabaseError, ForbiddenError, NexusError, RateLimitError
  - `nexus.export`: file_download_response, rows_to_csv
  - `nexus.file_lifecycle`: FileFace, quota_check
  - `nexus.harness`: LoopLimits, LoopOutcome, LoopStep, LoopView, parse_action
  - `nexus.infra`: get_beememory_base_url, get_llm_quota_config, get_promptmanager_config, get_uc_auth
  - `nexus.internal_endpoints`: require_service_token
  - `nexus.llm_cache`: PromptCache
  - `nexus.llm_rate_limiter`: LLMRateLimiter, get_llm_rate_limiter
  - `nexus.llm_utils`: is_retryable_error
  - `nexus.llm_verify`: verified_json_chat
  - `nexus.longtask`: make_journal
  - `nexus.media_tts`: TTSUnavailableError, cache_digest, synthesize_mp3
  - `nexus.middleware_auth`: DEFAULT_PUBLIC_API_PREFIXES
  - `nexus.middleware_base`: TokenCache
  - `nexus.mountain`: MoutainClient, get_moutain_client
  - `nexus.notify`: unread_status
  - `nexus.notify_api`: friendly_task_failure, notify_task_result
  - `nexus.rag_quality`: label_of
  - `nexus.repository`: paginate, paginate_skip
  - `nexus.response`: paginate_response
  - `nexus.sanitize`: sanitize_text_stream
  - `nexus.sqlite_migrate`: ensure_model_columns_sync
  - `nexus.untrusted`: UNTRUSTED_CONTENT_RULE, sanitize_untrusted, wrap_untrusted
  - `nexus.upload`: read_upload_with_limit, validate_upload
  - `nexus.usage_ledger`: SessionSource, UsageLedgerRow, record_usage, record_usage_bills, record_usage_error, usage_day
  - `nexus.user_auth`: create_user_auth, get_bearer_token
  - `nexus.user_display`: mask_email, mask_phone, resolve_display_name
  - `nexus.volc`: VolcArkClient, VolcArkError
  - `nexus.wanxiang`: AssetGateway, get_asset_gateway, get_wanxiang_client, make_uploads_router
  - `nexus.web_extract`: WebExtractError, fetch_page_text
  - `nexus.web_search`: WebSearchService

- **feat(gate)**: REL 发版门禁落位 scripts/s219_rel_surface_gate.py（ironman 同构独立体=S197 双源判例；基线=版本首钉父提交+版本锚定段检查+文件模块面提取）进 pytest tests/test_s219_rel_gate.py；公开面声明守底 tests/test_s219_declared_faces.py
- **changelog**: 本文件立档（此前 nexus 发版无 CHANGELOG，1.202.1 及以前历史见 git log/pyproject）；自 1.203.0 起版本 bump 必随段立档（门禁机械防复发）
- **quality**: pytest 基线 1725+1skip 对照全绿；根仓 census --gate 漂移基线 scripts/baselines/s219_drift_baseline.json 114 对分级在案
