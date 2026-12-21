# Knowledge Index
> Global | Updated: 2026-12-21 | Total: 11 entries

## bestpractice
- bp-llm-trace-evidence-layer | LLM全量取证层收归：存储核心(分桶/体积帽/blob溢出滚动/保留期清扫/fail-open)上移nexus.llm_trace；业务仓薄壳留settings.TRACE_DIR+gid分桶+_dir/MAX_FILE_BYTES测试钩子，每次调用前_sync()把钩子值configure下发以保monkeypatch有效、行为等价 | 2026-12-21
- bp-storage-atomic-jsonl-primitive | 原子写(tmp+os.replace)与JSONL尾部读/整库回写是无业务语义跨仓原语；收归判据=≥2应用同构手搓(miniDeploy/smartCode/arcade均有os.replace)非文件名像基建；消费仓只留re-export薄壳；read_jsonl tail按原始行截断(含空/坏行)再过滤，与旧read_rows逐字节对表 | 2026-12-21
- bp-circuit-backpressure-lift | 薄壳保留 API 面+delegate 平台原语+捕平台异常转业务异常三件套，clock 必须经 lambda 延迟求值保 monkeypatch 兼容；消费侧连续 OPEN 退避 2^n 封顶 4 倍治窗尾探测循环，恢复延迟只牺牲一个窗长 | 2026-12-10
- bp-minideploy-deploy-vs-restart-nexus-editable | miniDeploy返回deploy成功仅表示代码/配置更新，进程可能未重启（手册明示须核对pid）；nexus-backend以pip install -e指向master的~/workspace/nexus-backend，库改动生效=master git pull+应用进程重启 | 2026-10-08
- bp-notify-batch-send |  | 
- q-20261104-001827 | 超 400 行文件拆分判据是职责块数量不是行数：单类内聚文件（nexus llm.py 413 行单类/voice_session.py 419 行单类）拆分=职责单元搬家零收益判留；多职责块文件（streaming.py 498 行四块同居）才立拆分案，facade 三层单向依赖（primitives←机制←facade）+ 全符号 re-export 保导入面，测试收集器 ImportError 就是导入面守底（漏 re-export 当场红） | 2026-11-04

## bugs
- bug-asyncio-lock-selfdeadlock | 根因：持锁期间经嵌套调用链再次获取同一把非重入锁（asyncio.Lock/threading.Lock），永久挂起且无日志；修复：异步锁按 current_task 重入 + 刷新期哨兵回退缓存 + threading 改 RLock | 2026-09-29
- bug-lion-swallow-error-empty-discover | LionSDK把httpx异常吞成success:False返回值而非抛异常，_fetch_business_config只捕异常导致错误dict静默透传，get_uc_auth拿到空app_key，前端报认证服务未配置且后端零日志；修复：lion.py business/infra路径加last-good回退+失败warning日志 | 2026-10-08
- bug-service-auth-bearer-bypass |  | 
- s266-nexus-deadcode-batch-verdicts | 批量 __all__ 摘名按元素名删禁按行号（同行连带摘活名事故）；vendor 副本≠消费；零消费模块专测陪葬；普查器流式两遍法防 OOM | 2026-12-08

## refactor
- rf-dup-scan-self-blindspot-fix | 克隆检测器归一化四件套修 r154 盲区（簇 4→15 全真）；AST 归一化改动必须标本四连先行，unparse 回环假名须合法标识符 | 2026-11-04
