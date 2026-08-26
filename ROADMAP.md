# ROADMAP —— DataSage：MVP → v1.0 阶段性开发路径

> 本文档写给**零上下文接手本仓库的开发者（人类或 agent）**。
> 阅读顺序：`README.md`（定位与威胁模型）→ `AGENTS.md`（工程规约与架构不变量）→ 本文（做什么、按什么顺序、怎么算完成）。
> 工作方式：按 Phase 顺序推进；每个 Phase 的 DoD 全部满足才算关闭；任务逐项勾选，勾选状态随代码一起提交。

## 0. 一句话与完成态定义

**一句话**：沙箱数据分析 Agent——让答案里的每个数字都有出处。可信做成架构约束而非提示词约定：只有内核 `execute_result` 进入可信集合，答案数字必须命中可信集或可追溯为派生链，否则拒答重试。

**v1.0 完成态（以下全部满足即封版打 tag）**：
1. jupyter_client 真内核替换 FakeKernel（`TrustedValues` 协议零改动通过既有测试——接口对齐的最好证明）；
2. Docker/OrbStack 沙箱池替换 FakeSandbox，WARM/COLD 延迟换成实测数字（p50/p95 口径不变）；
3. 真实模型 planner/answer 闭环跑通（免费端点 Nemotron），校验器作为硬门禁下幻觉拦截保持双 0%（标定集同步扩容）；
4. DuckDB 下推实装 + >100MB 真文件基准（内存/耗时 vs pandas 对比表）；
5. 30–50 题业务风评测集 + 三件套完整报告（exact-match / 幻觉数值率 / on/off 消融）。

## 1. 当前状态快照（2026-08-25，Phase A/B/D 完成 + C 离线闭环 + E-lite）

94 个测试全绿（真内核/Docker 测试按环境自动启用）；`uv run datasage demo` EXIT=0。

| 模块 | 内容 | 状态 |
|---|---|---|
| `kernel_capture.py` | ★ 内核代理：iopub 四类消息捕获；仅 execute_result 入 `TrustedValues`；FakeKernel = 受限 DSL 微型求值器（白名单单一来源 restricted.py） | ✅ |
| `real_kernel.py` | ★ jupyter_client 真内核：user_expressions 结构化变量绑定；error 断 cell 对齐（idle 后恢复轮询）；超时 interrupt→重启链 | ✅ |
| `restricted.py` | ★ 受限分析子集单一来源：agent 静态门禁 = FakeKernel 强制执行 = 同一白名单；攻击面样本钉死 | ✅ |
| `answer.py` | ★ 幻觉数值校验器：归一化协议 / 相对 ε + 显示精度舍入容差 / 派生链审计 / 年份上下文识别 | ✅ |
| `calibration.py` | ★ 60 例自检标定集：误报率/漏报率双 0%（30/30 对称，含真模型实录语料） | ✅ |
| `attribution.py` | LMDI 加法分解 / Shapley 效率公理 / naive_sequential 顺序伪影对照 | ✅ |
| `profiler.py` | stdlib csv 画像 + 大表路由 + profile_csv_sampled 采样画像（大表不全量驻留） | ✅ |
| `pushdown.py` + `bench_duckdb.py` | DuckDB 下推实装：schema 机械翻译 SQL → execute_result 等价物入可信集；131MB 基准 pandas 1.05s/541MB vs duckdb 0.29s/126MB（docs/benchmark_duckdb.md） | ✅ |
| `sandbox_pool.py` / `docker_pool.py` | Fake 池离线默认；Docker 热池实测 WARM p50≈50-56ms / COLD≈210-295ms（Docker Desktop 28.5.1/macOS arm64），无网络+只读挂载隔离有测试 | ✅ |
| `llm.py` / `agent.py` | Nemotron 免费端点客户端（urllib 零依赖，key 仅环境变量）+ ScriptedLLM 替身；GroundedAgent 全门禁流水线；拒答带原因重试闭环（`datasage ask --offline` 确定性演示） | ✅ 离线闭环 |
| `harness.py` / `evalset.py` | exact-match + 幻觉数值率 + on/off 消融；31 题业务风评测集 gold 由内核计算；docs/eval_report.md | ✅ |

**已验证的招牌性质（不许退化）**：
- 标定集 60 例双 0%（`test_calibration.py::test_validator_zero_false_rates_on_calibration`）——任何校验器改动先跑它；
- stream 不入可信集（fake 与 real 内核各有测试钉死）——本项目的存在理由；
- fake/real 可信集口径等价（GMV 代码双跑一致）；
- 归因恒等式：LMDI Σcᵢ=Y₁−Y₀ 残差≈0；Shapley 效率公理；naive 的顺序伪影是对照组特性。

**Mock 边界诚实清单**：真模型消融已完成（2026-08-26 批次四，nemotron-3-ultra-free，数字见 docs/eval_report.md 真模型节）；Docker 测试无 daemon 自动 skip；gVisor/MCP 在 Phase F。

## 2. 硬约束（不可协商）

1. **免费资源红线**：禁止一切付费 API。真实模型只走 NVIDIA 托管 Nemotron 免费端点（OpenAI-compatible：base_url=`https://integrate.api.nvidia.com/v1`，key 从环境变量读取，严禁写死或入库）。jupyter/Docker 本地使用零成本。
2. **mock-first 与双轨制**：真内核/Docker 接入后，Fake 替身永远保留为默认离线路径；任何改动后 `uv run pytest -q` 全绿、`uv run datasage demo` EXIT=0。
3. **架构不变量**（详见 AGENTS.md，违反=设计倒退）：可信源边界只认 execute_result；校验器口径（相对容差、派生闭包、审计日志）；error 断 cell；归一化协议；模板渲染传原始浮点。
4. **标定集纪律**：新增校验器能力必须先加 case 再改实现；25 应放行 / 25 应拦截对称保持；边界样本口径（125 万量级容差 ±1.25 元等）写进 AGENTS.md，改容差逻辑先心算再跑双 0% 测试。
5. **工程规格**：Python ≥3.11；src 布局；uv 管理（uv.lock 入库）；ruff `line-length=100`、`select=["E","F","I","W"]`；CLI 用 Typer（保留 `@app.callback()`）+ rich。新增依赖（jupyter_client、docker、duckdb、fastembed 等）在 commit message 说明理由。
6. **提交纪律**：`git -c user.name="EthyleneC2H4" -c user.email="ethylene@users.noreply.github.com"`；每 Phase 至少一个 commit；收工时更新本文勾选一并提交。

## 3. 阶段总览

| Phase | 名称 | 依赖 | 现金支出 | 核心产出 |
|---|---|---|---|---|
| A | 真内核接入 | 无 | ¥0 | jupyter_client 替换 FakeKernel，协议零改动 |
| B | Docker 沙箱池 | A 可并行 | ¥0（本地 Docker） | 实测延迟替换固定值 |
| C | 真实模型闭环 | A, B 任一即可开工 | ¥0（免费端点） | planner/answer 真模型 + 校验器硬门禁 |
| D | DuckDB 下推实装 | 无 | ¥0 | >100MB 基准对比表 |
| E | 评测集扩展 + v1.0 封版 | C, D | ¥0 | 30–50 题评测集 + 报告 + tag v1.0 |
| F | 可选深化 | E | 视情况 | 多轮追问 / MCP server 化 / gVisor |

## 4. 各 Phase 详情

### Phase A：jupyter_client 真内核接入（纯本地，立即开工）✅ 2026-08-25
- [x] 新增 `real_kernel.py`：KernelManager 启动 ipython 内核，iopub 消息流映射到现有 `Msg` 四类
- [x] 变量绑定语义对齐：execute_result 的 `variable/value` 从 user_expressions 协议取——设计取舍写入模块 docstring
- [x] 超时链：单 cell 超时 → interrupt → 仍无响应则 kill 重启内核（状态从 checkpoint 恢复的语义说明进 docstring）
- [x] Session 增加 provider 参数：fake（默认）/ real；测试默认全走 fake
**DoD 达成**：GMV 分析代码 fake 与 real 双跑可信集一致（等价性测试）；pytest 默认路径不变绿；`TrustedValues.register_from` 一行未改。
**实现备注**：error 路径 ipykernel 不回传 user_expressions → idle 后补发纯 user_expressions 轮询恢复错误前绑定（忙窗口内请求会被 aborted，必须等 idle）；未命名表达式值刻意不入可信集。

### Phase B：Docker 沙箱池 ✅ 2026-08-25
- [x] `docker_pool.py`：acquire/release 接口对齐 Lease 语义；容器预启动常驻 + 回收
- [x] WARM/COLD 延迟实测替换固定值（保留常量名于 Fake 路径，实测环境 Docker Desktop 28.5.1/macOS arm64 注明）
- [x] 执行隔离验证：容器内无网络（network_mode=none）/ demo 数据只读挂载（写失败有测试）
- [x] 无 Docker 环境（CI/他人机器）自动跳过并提示，测试不受影响
**DoD 达成**：p50/p95 统计来自真实 acquire 序列；README 延迟表格换实测数字并注明环境。
**实测**：WARM p50 50–56ms / COLD 中位 210–295ms（口径：热取=健康确认 exec；冷=create+start+首次 exec 就绪）。

### Phase C：真实模型闭环（本项目从「机制证明」变「产品 demo」的一步）✅ 完成（2026-08-26 批次四真模型消融收尾）
- [x] `agent.py`：planner prompt（输入=画像摘要+问题，输出=受限分析代码）+ answer 渲染 prompt（输入=变量名列表+问题，输出=模板答案）
- [x] **代码生成走受限子集校验**：`restricted.py` 单一来源白名单（禁 import/属性访问/lambda/f-string/循环语句；调用仅限 8 个安全内建），FakeKernel 强制执行同一份——不可信代码永不直接入内核（攻击面样本测试钉死）
- [x] answer 必须过 AnswerValidator；拒答→重试循环真实发生（retry 时把未匹配数字与原因回传模型）
- [x] on/off 消融机制在 ScriptedLLM 上可复现（OFF 臂幻觉数字畅通出答案）；`datasage ask --offline` 产出拒答→重试→放行确定性日志
- [x] **真模型消融重跑**（2026-08-26 批次四）：opencode zen 免费档 nemotron-3-ultra-free，31 题 × OFF/ON 双臂——ON 臂 EM 93.5%/幻觉 0，OFF 臂 EM 96.8%/幻觉 1（唯一滑点「题干税率 13%」OFF 出仓、ON 被拦）；实录与免责口径见 docs/eval_report.md 真模型节
**DoD 达成**：离线端到端演示 + 真模型双臂消融均完成（问题→门禁→执行→grounded 答案→拒答重试在真 LLM 上全程走通）。
**实现备注**：llm.py 用 urllib 直连 OpenAI-compatible 端点（零新依赖）；key 只读 NVIDIA_API_KEY / OPENCODE_API_KEY 环境变量；zen 免费档由 ZEN_FREE_MODELS 白名单结构性门禁（付费 ID 构造期即拒）。

### Phase D：DuckDB 下推实装 ✅ 2026-08-25
- [x] route 判定 duckdb 后真正走 SQL 下推：列裁剪 + 聚合下推生成（从画像 schema 机械翻译，类型映射 int→BIGINT/float→DOUBLE；表达式标识符白名单校验，不需要 NL→SQL）
- [x] 合成 >100MB CSV 基准：500 万行/131MB 确定性数据，pandas 全量 1.05s/541MB vs duckdb 下推 0.29s/126MB
- [x] 结果仍走 TrustedValues 协议（SQL 查询结果以 execute_result 等价物登记）
**DoD 达成**：基准表入库 docs/benchmark_duckdb.md；大文件路径与小文件路径在同一测试套件下确定性可测（小合成文件 + 参数化阈值）。
**实现备注**：全量画像在大表上本身 GB 级驻留 → 新增 profile_csv_sampled/count_rows_fast 采样画像（基准公平性与大表可用性双收益）；duckdb 受控配置 threads=4 + memory_limit=512MB 脚注注明。

### Phase E：评测集扩展 + 封版 ✅ 完成（2026-08-26 tag v1.0）
- [x] 自建业务风评测集：**31 题**（GMV/留存/转化/毛利/CAC/ROI 等口径，gold 由内核计算而非人工拍定；2026-08-26 批次二自 17 题扩容），三件套报告 docs/eval_report.md（ON: exact 100%/幻觉 0.00；OFF: exact 0%/幻觉 1.00，扩容后双零保持）
- [x] 年份等裸数字上下文的语义识别改进：先扩标定集 case（跑出 16% 漏报证据）再改提取器，维持双 0%；收窄口径（紧跟「年」才豁免）由 bad-year-guard 守卫钉死
- [x] 渲染精度舍入容差（rounding_slack）：模板 :.1%/:.2f 诚实舍入不再误拦；边界样本「24.06 vs 24.038 必拦」「650001 必拦」进标定集
- [x] 真模型消融报告页（docs/eval_report.md 真模型节，含关键实录四条）+ 标定集从真模型语料扩容（50→60 例，30/30 对称，good/bad-real-* 取自实录形态，双 0% 保持）
- [x] README 数字区终版核对；`git tag v1.0` 已打（a151d22，诚实门禁达成后）
**DoD 部分**：评测集带生成脚本可复现 ✅；报告含招牌数字最新实测值 ✅；v1.0 tag 未打（依赖上项）。

### Phase F：可选深化
多轮对话式追问（同会话增量分析，可信集跨轮累积）；MCP server 化（把「grounded 提问」暴露为 MCP 工具）；gVisor 云主机沙箱验证；FastAPI 服务网关。

## 5. 明确不做（v1.0 scope 之外）

NL→SQL 的开放域 Text2SQL 竞赛向优化（我们做的是「答案守门」不是「SQL 生成」）；训练/微调任何模型；多租户数据隔离；可视化 dashboard。

## 6. 新会话上手清单

1. `cd datasage && uv sync && uv run pytest -q && uv run datasage demo` —— 确认基线全绿（无 Docker daemon: 143 passed + 17 deselected / EXIT=0；真内核/Docker 测试按环境自动启用），重点看第④幕标定集表格的双 0%；
2. 通读 `AGENTS.md` 架构不变量区与本文 §1–§2；
3. `git log --oneline` + 本文勾选状态 ⇒ 定位当前 Phase；
4. 从第一个未完成 Phase 开工（当前：Phase C 真模型消融，需 NVIDIA_API_KEY）；
5. 收工：pytest 绿 → 更新本文勾选 → commit。

## 7. 进度记录与方案修订（2026-08-25 执行批次）

**已完成**：Phase A ✅ / B ✅ / D ✅ 全量 DoD；Phase C 离线闭环 + E-lite。

**2026-08-26 批次（真模型端到端前的离线前置全清）**：
1. **agent × real_kernel 打通**（§9.2-1）：`GroundedAgent(session=...)` 注入口；
   bootstrap 改走 `Session.seed_namespace` 装配语义——seed 属可信输入数据，
   双 provider 均不入可信集（float 亦然），agent 级 fake/real 等价性 +
   真内核端到端拒答重试由 `tests/test_agent_real_kernel.py`（real_kernel marker）
   钉死。真模型消融的最后一个架构阻塞项清除。
2. **NemotronClient 重试/退避**（§9.2-10）：429/5xx/URLError/超时线性退避
   （n·backoff_s，max_retries=2），4xx 其余立即失败；sleep 注入离线可测
   （tests/test_llm_retry.py）。
3. **cli ask 画像摘要接自动管线**（§9.2-12）：新增 `profiler.profile_records()`，
   手写摘要字符串删除（tests/test_cli.py 冒烟守卫）。
4. **marker 分层文档化**（§9.2-15）：README 测试区补 `-m "not docker"` 用法。
5. **对抗式评审加固**（12 raw → 6 confirmed 全落地）：seed 装配前置校验
   （键=合法标识符、值=repr 字面量往返，双 provider 同口径早失败，防装配
   cell 注入）+ real 分支装配失败响亮抛错 + llm 畸形 200 响应体纳入重试与
   RuntimeError 契约 + `max_retries` 负值 clamp + `profile_records` 异构键
   缺失口径矩阵化（键缺席/None 同计缺失）；注入会话跨 ask 累积语义以
   docstring + 测试钉死；float seed 不入可信集在 real provider 侧补钉。

验证：全套件 120 passed + 5 skipped（无 Docker daemon，real_kernel 12 项在内）；
`datasage demo` EXIT 0；ruff 全仓通过。
注：并行进行的 DABstep 接入已另行提交（53c0201），不属本批次。

**2026-08-26 批次三（记录统一 + 派生链性能）**：
1. **episode 记录统一**（§9.2-13）：EpisodeResult 字段对齐 AgentResult
   （correct→ok、final_answer→answer、rejected_once→rejections 列表）；
   新增 `agent_episode()`（ScriptedLLM 驱动真 GroundedAgent 流水线）与
   `aggregate_episodes()` 统一聚合入口——三件套报告自此覆盖 agent 臂
   （31 题 exact-match 100%/幻觉 0.00 入 docs/eval_report.md）。
2. **派生链性能重构**（§9.2-2）：`_derive` 组合枚举改目标反演——加减与乘解出
   另一操作数的精确容差区间后二分定位、三值和 O(n²)、除法比值区间反解
   （退化回退线性扫），命中一律 close() 精确复核，语义与审计标签不变；
   标定集双 0% 原样通过。实测 n=220 拒答路径 2.5s → 10ms（~245×），
   n=1000 为 222ms（三值和平方项主导）。重写守卫样本（两值差/三值和）
   先行入库；性能回归钉上限 1.2s 只锁悬崖消失。
3. **max_combo 暴露**：GroundedAgent 构造参数 + CLI `ask --max-combo`，
   收紧派生闭包宽度成为显式配置（max_combo=1 时两值派生被拒答，有测试钉死）。

验证：全套件 143 passed + 17 deselected（无 Docker daemon）；demo EXIT 0；ruff 全仓通过。

**2026-08-26 批次二（封版前置：评测集扩容 + CI 门禁）**：
1. **评测集扩容 17 → 31 题**（§9.1-3）：新增 14 道业务题（年度求和/货币化率/
   毛利率/CAC/ROI/周环比/达成率/含税价/复购/取消率/妥投时长/会员渗透/
   退款金额/库存周转），沿用「gold 由内核计算、模板只引用变量」纪律，
   扩容零改 harness——ON 臂 exact-match 100%/幻觉 0 与 OFF 臂崩塌由既有
   行为测试自动覆盖并保持双零；docs/eval_report.md 同步实测值。
2. **最小 CI 门禁**（§9.2-14）：`.github/workflows/ci.yml`——uv sync + ruff +
   离线 pytest（`-m "not docker and not real_kernel"`）+ demo EXIT 0，与本地
   提交前门禁严格同口径；Docker/真内核测试按 mock-first 双轨制留在本地环境。

**2026-08-26 批次四（真模型消融 + 标定集真语料扩容，§9.1-1/-2 全清）**：
1. **zen 免费档接入**：`OpenAICompatClient` 基类抽出重试/退避机制，
   新增 `ZenClient`——`ZEN_FREE_MODELS` 白名单结构性门禁（官方价目表核实 $0，
   付费 ID 构造期即拒，红线从约定升级为架构）；请求带 datasage UA 过
   Cloudflare（实测默认 python UA 被 403 error 1010 拦截）；CLI
   `ask --backend zen --model <id>`，无 key/付费 ID 友好退出。
2. **真模型消融**（§9.1-1）：`harness.real_llm_episode` / `run_real_ablation`
   ——probe 命名空间整体作 bootstrap 种子（不入可信集），单题失败不炸整批、
   transcript 增量落盘供采语料。nemotron-3-ultra-free 31 题 × 双臂串行 35min：
   ON 臂 EM 93.5%/幻觉 0/1 例拒答重试恢复；OFF 臂 EM 96.8%/幻觉 1；
   唯一 episode 失败根因 = reasoning 散文挤爆 planner token 预算（复跑第 2 次
   即成，待办：planner max_tokens 提高）。
3. **标定集真语料扩容**（§9.1-2）：50 → 60 例（30/30 对称），good-real-* /
   bad-real-* 十例全取自实录形态（浮点尾数/全精度引用/CJK 无空格/裸比率/
   百分比渲染 × 镜像守卫），双 0% 保持，demo 幕④ 显示 60|30|30|0%|0%。

验证：143 passed + 17 deselected（纯离线）；demo EXIT 0；ruff 全仓通过。

**对本方案的修订**（执行中确认的改进）：
1. **年份上下文改进从 E 提前为 C 的前置**——真模型答案必然带「2024 年」表述，
   不修则真实闭环被误拦。按标定集纪律先加 case（跑出 16% 漏报证据）再改实现。
2. **舍入容差是新发现的校验器缺陷**：模板 :.1%/:.2f 诚实舍入被严格 ε 误拦
   （评测集 exact-match 因此只有 71%）。修复口径 = ±0.5·10^(-显示小数位)·单位，
   由 good/bad-rounded 样本双向钉死。
3. **新依赖一律 optional extras**（kernel/sandbox/pushdown），核心保持 typer/rich；
   llm.py 用 urllib 直连避免 openai SDK。理由见各 commit message。
4. **受限 DSL 抽独立模块 restricted.py**：静态门禁与替身强制执行共用一份白名单，
   防两套规则漂移（原方案只说「复用 kernel_capture 思路」）。
5. **采样画像 profile_csv_sampled**：全量画像在大表上 GB 级驻留（基准实测），
   既污染基准公平性也违背大表初衷，属 Phase D 实装时必须解决的前置缺陷。

**v1.0 封版门禁（诚实口径）**：~~NVIDIA_API_KEY 配置 → 真模型 ON/OFF 双臂消融 +
真语料标定扩容 → 评测集补至 30–50 题~~（前三项已完成，2026-08-26 批次二/四）→
剩 README 终版核对 → tag v1.0。此前不打 tag。

## 8. 完成度总览（截至 2026-08-26 批次四）

**基线门禁**：143 passed + 17 deselected 全绿（真内核/Docker 按环境自动启用）；`datasage demo` EXIT 0；
ruff 通过；标定集 60 例双 0%；全程离线确定性可复现。

| Phase | 完成度 | 关键实测产出 |
|---|---|---|
| A 真内核 | ✅ 100% | fake/real 可信集等价测试；error 断 cell 对齐；user_expressions 绑定协议 |
| B Docker 池 | ✅ 100% | WARM p50 50–56ms / COLD 中位 210–295ms（Docker Desktop 28.5.1/macOS arm64）；无网络+只读隔离有测试 |
| C 模型闭环 | ✅ 100% | 受限 DSL 门禁 + Agent 全流水线 + 拒答重试闭环；真模型双臂消融完成（ON 幻觉 0 / OFF 幻觉 1，实录见 eval_report） |
| D DuckDB 下推 | ✅ 100% | 131MB 基准：pandas 1.05s/541MB vs duckdb 0.29s/126MB；结果走 TrustedValues 协议 |
| E 评测+封版 | ✅ 100% | 31 题评测集 + 三件套报告 + 真模型消融报告页；60 例标定集（含真语料）；tag v1.0 已打 |
| F 可选深化 | 未开工 | 多轮追问 / MCP server / gVisor / FastAPI |

## 9. 待办与已知缺陷清单（诚实清单，供后续接手者按序领取）

### 9.1 v1.0 封版阻塞项

1. ✅ **已完成（2026-08-26 批次四）** 真模型消融：opencode zen 免费档
   `nemotron-3-ultra-free`（白名单门禁），31 题 × OFF/ON 双臂如实报告——
   ON 臂 EM 93.5%/幻觉 0，OFF 臂 EM 96.8%/幻觉 1；详见 docs/eval_report.md。
2. ✅ **已完成（2026-08-26 批次四）** 标定集真语料扩容：50 → 60 例，
   30/30 对称与双 0% 保持，样例取自实录表述形态及其镜像守卫。
3. ✅ **已完成（2026-08-26 第二批）** 评测集扩容：17 → 31 题，沿用「gold 由内核计算」
   纪律，ON 臂 exact-match 100%/幻觉 0 与 OFF 臂崩塌由测试钉死。
4. ✅ **已完成（2026-08-26）** README 终版核对 + `git tag v1.0`——v1.0 封版。

### 9.2 已知缺陷与技术债（按影响排序）

**架构层**
1. ✅ **已修复（2026-08-26 批次）** agent × real_kernel 打通：`GroundedAgent` 增加
   `session` 注入口；bootstrap 改走 `Session.seed_namespace`「装配 cell」语义——
   seed 属可信输入数据，fake/real 双 provider 均不入可信集；agent 级 fake/real
   等价性由 `tests/test_agent_real_kernel.py` 钉死。
2. ✅ **已修复（2026-08-26 第三批）** 派生链性能悬崖：`_derive` 改「目标反演」
   （加减乘精确容差区间二分定位、三值和 O(n²)、除法比值区间反解），n=220 拒答路径
   实测 2.5s → 10ms；`max_combo` 暴露到 GroundedAgent/CLI `--max-combo`。
3. **派生链严格 ε × 渲染舍入的组合盲区**：模型若不把派生值落成变量而直接写
   舍入形式（"占比 53.8%" 但 share 未入可信集），会被误拒。当前靠 planner prompt
   强制赋值规避；根治需派生路径也接受 slack——先加标定 case 论证误报风险再改。
4. **TrustedValues 只收 float**：非数值结论（TopN 城市名、趋势判断）无法入可信集，
   答案只能含数值主张。协议扩展属 Phase F 议题（需重新论证可信源语义）。

**校验器层**
5. **年份豁免的相邻误拦**："2023 同比增长…"（年份后不紧跟「年」）仍被当主张拦截。
   收窄口径是刻意取舍（bad-year-guard 钉死），真语料扩容时量化出现频率再决定放宽。
6. **整数舍入容差 ±0.5 的理论攻击面**：整数声明差 ≤0.5 放行是诚实舍入的代价，
   当前无实际风险但需在标定集保持守卫样本。

**执行层**
7. **Docker 容器回收不复位**：release 后容器内文件系统/exec 状态残留，跨任务污染
   理论可行。改进：recycle 时 exec 清理工作目录，或按任务重建轻量容器。
8. **route 行宽估算仍是启发式**（head 采样宽度×2 上界放大），未用真实字节分布校准。
9. **run_pushdown 别名清洗粗糙**：分组键含特殊字符时 replace 不完备（当前 -/_ 处理）。

**LLM 层**
10. ✅ **已修复（2026-08-26 批次）** NemotronClient 线性退避重试：429/5xx/
    URLError/超时按 n·backoff_s 重试 max_retries 次，耗尽如实抛错；
    sleep 参数注入保证离线确定性测试。
11. **answer prompt 列出全部可信变量**：多变量场景 prompt 膨胀 + 无关业务数字外泄面
    （威胁模型边界 a 的缺口）；改进 = 按问题相关性筛选注入。
12. ✅ **已修复（2026-08-26 批次）** cli ask 画像摘要改走自动管线：
    新增 `profiler.profile_records()`（内存记录机械画像），手写字符串删除。
13. ✅ **已修复（2026-08-26 第三批）** episode 记录统一：EpisodeResult 字段对齐
    AgentResult（ok/answer/rejections）；`agent_episode()` 让三件套报告覆盖 agent 臂
    （31 题 exact-match 100%/幻觉 0）。

**工程层**
14. ✅ **已完成（2026-08-26 第二批）** 最小 CI 门禁：`.github/workflows/ci.yml`
    （uv sync + ruff + `pytest -m "not docker and not real_kernel"` + demo EXIT 0）。
15. ✅ **已修复（2026-08-26 批次）** marker 分层用法（`pytest -m "not docker"`
    等）已文档化到 README 测试区。
16. **demo 六幕未更新**：未展示真内核等价性、下推、agent 拒答重试等新能力；
    第①幕 assert 裸抛在 rich 输出下不友好。
17. **ruff 规则集窄**（E/F/I/W）：安全敏感项目可评估启用 S（bandit）规则组。

### 9.3 复验命令（接手者自检）

```bash
uv sync --all-extras && uv run pytest -q
# 无 Docker daemon: 143 passed + 17 deselected（按设计降级）；daemon 在场时另跑 5 个 docker 用例
uv run datasage demo                              # EXIT 0，第④幕双 0%
uv run datasage ask                               # 拒答→重试→放行记录，EXIT 0
uv run python -c "from datasage.evalset import render_report; print(render_report())"
cat docs/benchmark_duckdb.md docs/eval_report.md  # 实测数字出处
```

## 10. DABstep 真实基准接入轮（2026-08-26 批次，commit 见 git log）

### 10.1 本轮交付

1. **`dabstep.py` 新模块**：任务加载（dev 带 gold 10 题 / all 450 题无 gold）、
   HF 镜像抓取命令 `datasage dabstep-fetch`（直连 huggingface.co 超时环境走 hf-mirror，
   数据 ~24MB 落 `data/dabstep/`，已 gitignore，fetch 可复现）、
   **pandas 执行后端**（payments.csv/fees.json 预载；顶层 float 赋值按 execute_result
   等价语义登记 TrustedValues——与 kernel_capture 可信源边界完全同构）、
   规则化 code-gen 基线（4 类题型模式表）、DABstep 归一化 exact-match 协议、
   报告与提交文件导出。
2. **CLI**：`datasage dabstep-fetch` / `datasage dabstep-report --split dev|all`。
3. **测试 +8**（全离线合成迷你帧）：模式表覆盖 / 可信集契约（答案数字必过
   AnswerValidator）/ 归一化协议 / 未作答诚实计数。全量 110 passed。

### 10.2 实测数字（真实数据，零 LLM 成本）

| 指标 | 数值 | 说明 |
|---|---|---|
| EM(全量) dev 集 | **30% (3/10)** | 规则基线，easy 3/3 全对 |
| EM(已答) | 60% (3/5) | 模式表未覆盖题型诚实计未作答 |
| 幻觉数值率 | **0 个** | 答案数字全部来自 pandas 执行可信集 |

对照：DABstep hard 档官方 SOTA ≈14.55%（LLM agent）；本基线只覆盖 4 类题型，
数字意义 = 管线真实性验证而非模型能力结论。

### 10.3 dev 校准记录（口径考古）

- 题 49「fraud top country」：gold 对应**欺诈率排名**（BE 10.85% 最高）而非欺诈
  计数（NL 2955 最高）——已按率口径修正 solver；
- 题 70「high-fraud fine」：manual.md 无显式罚款阈值；取 fees.json 月欺诈率分档
  最高档边界 >8.3% 为罚款线（Martinis 实测 8.0% 未越界 → Not Applicable ✓）；
- 题 1273「average fee」：直译口径（scheme+credit 全部规则均值=0.117667）与 gold
  （0.120132）不符——官方匹配语义含其他约束，**留作已知偏差**，不强凑。

### 10.4 待办（按序）

1. fee 匹配语义对齐官方 baseline（HF Space 有公开 baseline 代码可考）；
2. all 集 450 题出全量答案文件提交官方排行榜，取回服务端评分作第二锚点；
3. LLM code-gen 后端接入（Nemotron 免费节点）——harness 只需换 `solve()`，
   同一管线直接产出「真模型 vs 规则」对比臂。
