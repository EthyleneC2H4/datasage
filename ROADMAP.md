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

## 1. 当前状态快照（MVP，commit `3b9e8dc`，2026-08-25）

43 个离线确定性测试全绿；`uv run datasage demo` 六幕 EXIT=0。

| 模块 | 内容 | 状态 |
|---|---|---|
| `kernel_capture.py` | ★ 内核代理：iopub 四类消息捕获；仅 execute_result 入 `TrustedValues`（stream 永不入）；FakeKernel = ast 白名单微型求值器 | ✅ |
| `answer.py` | ★ 幻觉数值校验器：归一化协议 / 相对容差 ε=1e-6 / ≤3 值四则派生链审计 / `%` 双语义 | ✅ |
| `calibration.py` | ★ 50 例自检标定集：误报率/漏报率双 0%（护栏自身可靠性有数字） | ✅ |
| `attribution.py` | LMDI 加法分解（Σcᵢ=Y₁−Y₀ 无残差）/ Shapley 效率公理 / naive_sequential 顺序伪影对照 | ✅ |
| `profiler.py` | stdlib csv 画像 + 大表路由决策（>100MB 估算 → DuckDB 下推位） | ✅ |
| `sandbox_pool.py` | 容器热池 mini（FakeSandbox，WARM 180ms / COLD 2400ms 固定演示值） | ✅ |
| `harness.py` | exact-match 免 LLM-judge + 幻觉数值率 + validator on/off 消融（OFF 臂 ×1.07 美化：exact match 0% vs ON 100%，幻觉数 1.00 vs 0.00） | ✅ |

**已验证的招牌性质（不许退化）**：
- 标定集 50 例双 0%（`test_calibration.py::test_validator_zero_false_rates_on_calibration`）——任何校验器改动先跑它；
- stream 不入可信集（`test_kernel_capture.py::test_stream_is_not_trusted`）——本项目的存在理由，禁止任何「方便起见收进来」的改动；
- 数字提取 ASCII 前置守卫：「Q2」/「v1.2」内数字不提取；已知局限=年份等裸数字上下文仍被当主张校验（改进项在 Phase E）;
- 归因恒等式：LMDI Σcᵢ=Y₁−Y₀ 残差≈0；Shapley 效率公理；naive 的顺序伪影是对照组特性，不得「修复」。

**Mock 边界诚实清单**：FakeKernel（ast 白名单）、FakeSandbox（固定延迟）、无真实模型调用（harness 是脚本化 agent）、DuckDB 只做路由决策未实装。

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

### Phase A：jupyter_client 真内核接入（纯本地，立即开工）
- [ ] 新增 `real_kernel.py`：KernelManager 启动 ipython 内核，iopub 消息流映射到现有 `Msg` 四类（stream/execute_result/error/display_data）
- [ ] 变量绑定语义对齐：execute_result 的 `variable/value` 从 user_expressions 或 `_repr_json_` 协议取——设计取舍写入模块 docstring
- [ ] 超时链：单 cell 超时 → interrupt → 仍无响应则 kill 重启内核（状态从 checkpoint 恢复的语义说明进 docstring）
- [ ] Session 增加 provider 参数：fake（默认）/ real；测试全走 fake
**DoD**：同一批 GMV 分析代码在 fake 与 real 双跑产出一致的可信集；pytest 默认路径不变绿；`TrustedValues.register_from` 一行未改。
**风险**：ipython 消息细节（display_data 多模态、rich 输出）超出现有四类 → 允许新增第五类但必须显式不进可信集并加测试钉死。

### Phase B：Docker 沙箱池
- [ ] `docker_pool.py`：acquire/release 接口对齐 Lease 语义；容器预启动常驻 + 回收
- [ ] WARM/COLD 延迟实测替换固定值（保留常量名，注释标注实测环境 OrbStack/Docker Desktop 版本）
- [ ] 执行隔离验证：容器内无网络（可选 flag）/文件系统只读挂载 demo 数据
- [ ] 无 Docker 环境（CI/他人机器）自动跳过并提示，测试不受影响
**DoD**：p50/p95 统计来自真实 acquire 序列；README 延迟表格换实测数字并注明环境。

### Phase C：真实模型闭环（本项目从「机制证明」变「产品 demo」的一步）
- [ ] `agent.py`：planner prompt（输入=画像摘要+问题，输出=受限分析代码）+ answer 渲染 prompt（输入=变量名列表+问题，输出=模板答案）
- [ ] **代码生成走受限子集校验**：生成代码先过 ast 白名单检查（复用 kernel_capture 思路）再执行——不可信代码永不直接入内核
- [ ] answer 必须过 AnswerValidator；拒答→重试循环真实发生（retry 时把校验失败原因回传给模型）
- [ ] on/off 消融在真模型上重跑：OFF 臂靠 system prompt「请勿修改数字」（祈祷组），ON 臂走校验器（架构组）——预期 ON 臂幻觉率显著低，无论结果如实报告
- [ ] 标定集同步扩容：真模型答案语料里采样新 case（尤其中文口语化表述），维持双 0%
**DoD**：端到端演示——自然语言问题 → 生成代码 → 内核执行 → grounded 答案；一次真实的拒答→重试→放行录屏/日志；消融对比表。
**风险**：免费端点的代码生成质量不足 → 收窄任务域（聚合统计类）并在报告声明 scope；绝不放松校验器来「让 demo 好看」。

### Phase D：DuckDB 下推实装
- [ ] route 判定 duckdb 后真正走 SQL 下推：列裁剪 + 聚合下推生成（从画像 schema 机械翻译，不需要 NL→SQL）
- [ ] 合成 >100MB CSV 基准：pandas 全量 vs duckdb 下推的峰值内存/耗时对比表
- [ ] 结果仍走 TrustedValues 协议（SQL 查询结果以 execute_result 等价物登记）
**DoD**：基准表入库 docs/；大文件路径与小文件路径在同一测试套件下确定性可测（小合成文件 + 参数化阈值）。

### Phase E：评测集扩展 + 封版
- [ ] 自建 30–50 题业务风评测集（GMV/留存/转化口径，gold 由 SQL/内核计算而非人工拍定）或接入 BIRD 子集
- [ ] 年份等裸数字上下文的语义识别改进：先扩标定集 case 再改提取器，维持双 0%
- [ ] 三件套完整报告页：exact-match / 幻觉数值率 / on/off 消融 + 归因组件示例
- [ ] README 数字区换实测值；`git tag v1.0`
**DoD**：评测集带生成脚本可复现；报告含所有招牌数字的最新实测版本。

### Phase F：可选深化
多轮对话式追问（同会话增量分析，可信集跨轮累积）；MCP server 化（把「grounded 提问」暴露为 MCP 工具）；gVisor 云主机沙箱验证；FastAPI 服务网关。

## 5. 明确不做（v1.0 scope 之外）

NL→SQL 的开放域 Text2SQL 竞赛向优化（我们做的是「答案守门」不是「SQL 生成」）；训练/微调任何模型；多租户数据隔离；可视化 dashboard。

## 6. 新会话上手清单

1. `cd datasage && uv sync && uv run pytest -q && uv run datasage demo` —— 确认基线全绿（43 tests / EXIT=0），重点看第④幕标定集表格的双 0%；
2. 通读 `AGENTS.md` 架构不变量区与本文 §1–§2；
3. `git log --oneline` + 本文勾选状态 ⇒ 定位当前 Phase；
4. 从第一个未完成 Phase 开工；涉及真实 API key 时向用户确认环境变量已配置；
5. 收工：pytest 绿 → 更新本文勾选 → commit。
