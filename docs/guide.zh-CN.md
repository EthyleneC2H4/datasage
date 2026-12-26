# DataSage · 执行与验证

[返回首页](../README.zh-CN.md) · [English](guide.md)

## 架构

```mermaid
flowchart TD
    Q["❓ 问题"] --> PL["Planner LLM<br/>（画像摘要 + 问题）"]
    PL --> G["受限 DSL 静态门禁<br/>AST 白名单 · 单一来源"]
    G --> K(["内核执行<br/>FakeKernel ⇄ 真实 jupyter_client"])
    K -- "stream / display_data / error" --> X["⛔ 永不入可信集"]
    K -- "仅 execute_result ★" --> TV[("TrustedValues")]
    TV -- "可信变量名清单" --> AL["Answer LLM"]
    AL --> V{"AnswerValidator"}
    V -- "每个数字 ∈ 可信集<br/>或 ≤3 值派生链" --> OK["✅ grounded 答案"]
    V -- "存在未匹配数字" --> RJ["🚫 拒答 + 原因"] -- 重试 --> AL
```

**引擎可互换而不松动边界**：FakeKernel（离线确定性）、真 Jupyter 内核
（`datasage[kernel]`）、Docker 沙箱池（`datasage[sandbox]`）、DuckDB 下推
（`datasage[pushdown]`）都以同一份 execute_result 等价协议登记结果。

## 快速开始

```bash
git clone https://github.com/EthyleneC2H4/datasage.git
cd datasage
uv sync                        # 核心依赖仅 typer + rich
uv run pytest -q               # 全套件离线通过（extras 在场自动启用更多测试）
uv run datasage demo           # 六幕演示 —— EXIT 0 即通过（第④幕展示标定集双 0%）
uv run datasage ask "总 GMV 是多少？" --offline   # grounded agent 确定性演示
uv run datasage profile data.csv                  # 数据画像 + 路由决策
uv run datasage attribute                         # 波动归因三方法对照
```

<details>
<summary><b>拒答 → 重试 → 放行 全记录</b>（<code>ask --offline</code> 真实输出）</summary>

```text
─────────────────────────── Grounded Agent 执行记录 ────────────────────────────
问题: What was total GMV?
生成代码（受限子集静态门禁通过）:
total = sum(r['gmv'] for r in rows)
  拒答 round1: 1 个数字不在可信集合及其派生闭包内 未匹配=['1774.6']
轮次: answer=2, planner=1
可信集: {'total': 1658.5}
✓ grounded 最终答案: 总 GMV 为 1658.5 元。
```

第一轮模型试图输出 `1774.6`（= 真值 × 1.07，经典「美化」）；校验器拦下、说明原因，
第二轮模型用内核算出的 `1658.5` 干净放行。

</details>

### 可选集成（extras 保持核心精简）

```bash
uv sync --extra kernel --extra sandbox --extra pushdown
uv run pytest -q               # Docker / 真内核测试在环境具备时自动启用
```

### 真模型闭环 —— 只走免费端点

DataSage 有硬性**免费红线**：真模型只走核实过 $0 的端点，key 只从环境变量读取。

```bash
export NVIDIA_API_KEY=...       # NVIDIA 托管 Nemotron 免费端点
uv run datasage ask "..." --no-offline

export OPENCODE_API_KEY=...     # opencode zen 免费档 —— 结构性白名单：
uv run datasage ask "..." --no-offline --backend zen   # 付费模型 ID 构造期即拒
```

`llm.ZEN_FREE_MODELS` 是结构性门禁而非文档约定：用白名单外的模型 ID 构造客户端
会立即抛错。

## 实测结果

以下全部数字均有入库、可复现的出处——见
[`docs/eval_report.md`](../docs/eval_report.md) 与 [`docs/benchmark_duckdb.md`](../docs/benchmark_duckdb.md)。

**校验器标定**（60 例，30/30 对称，含真模型语料）：

| 样例数 | 应放行通过 | 应拦截拦截 | 误报率 | 漏报率 |
|---|---|---|---|---|
| 60 | 30/30 | 30/30 | **0%** | **0%** |

**业务评测集**（31 题，gold 由内核计算——非人工拍定、无 LLM 判官）：

| 臂 | exact match | 题均幻觉数值 | 轮次 |
|---|---|---|---|
| Scripted · validator OFF（×1.07 注入） | 0% | 1.00 | 1.00 |
| Scripted · validator ON | 100% | 0.00 | 1.00 |

**真模型消融**（`nemotron-3-ultra-free`，31 题 × OFF/ON 双臂）：

| 臂 | 放行答案 | exact match | 幻觉数值 | episode 失败 |
|---|---|---|---|---|
| OFF | 31（100%） | 96.8% | **1** | 0 |
| ON | 30（96.8%） | 93.5% | **0** | 1 |

ON 臂以 ~3 个百分点 exact-match 的代价（一轮重试 + 一次瞬时 episode 失败）
换取**零无出处数字出仓**。

**大文件基准**（500 万行 / 131 MB 合成 CSV，分组聚合）：

| 引擎 | 耗时 | 峰值内存 |
|---|---|---|
| pandas 全量 | 1.05 s | 541 MB |
| DuckDB 下推 | 0.29 s（**3.6×** 快） | 126 MB（**省 4.3×**） |

**沙箱池延迟**（Docker Desktop 28.5.1 / macOS arm64）：WARM p50 ≈ 50–56 ms、
COLD 中位 ≈ 210–295 ms——统计来自真实 acquire 序列，替换固定演示值。

**外部锚点**：规则 code-gen 基线在 [Adyen DABstep](https://huggingface.co/datasets/adyen/DABstep)
dev 集 EM 30%、**幻觉数值 0 个**——证明管线跑得动真实脏数据，不止合成夹具。

## 关键设计取舍

- **Kernel proxy，不是 CodeAct**。CodeAct 让数字经 stdout 回流，结构已丢失；
  这里变量绑定发生在内核侧，校验器只信结构化 `execute_result`——信任的建立点
  在协议层，而不是拿另一个 LLM 去「检查」上一个 LLM（那只是换个位置放幻觉）。
- **百分号双语义**。`24%` 同时给 `[0.24, 24]` 两组候选值——刻意用小概率漏报换
  误报率下降，风险大小由标定集量化兜底。
- **容差的两种诚实豁免**。相对 ε=1e-6 吸收浮点求和顺序漂移；显示精度舍入容差
  （±0.5·末位单位）接受模板的诚实渲染（`53.8%` 是 0.538461… 的诚实显示）。
  两者的篡改侧都由守卫样本钉死不放行。
- **受限 DSL 单一来源**。agent 静态门禁与 FakeKernel 强制执行共用一份白名单模块
  ——两套规则必然漂移，一份规则才能被测试钉死。
- **归因恒等式即契约**。LMDI 满足 Σcᵢ = Y₁−Y₀ 零残差；Shapley 满足效率公理；
  `naive_sequential` 刻意带着顺序伪影作对照组——那是演示素材，不要「修复」它。

## 诚实的威胁模型（MVP 边界）

| 攻击面 | 已处置 | 明确不管 |
|---|---|---|
| 原始数据进 prompt 泄隐私 | 画像摘要 + 采样 head，行数据不出本机 | 多租户隔离 |
| 答案数字被改写 | 可信集 + 派生链 + ε/舍入容差 | 公式错但数值巧合合法的语义级篡改 |
| 代码执行副作用 | 受限 DSL 门禁 + 无网络只读 Docker 沙箱 | gVisor 级内核逃逸 |
| 归因结论拍脑袋 | 恒等式分解 + naive 对照组 | 因果推断（相关≠因果，如实声明） |

已知缺陷与技术债公开记录在 [`ROADMAP.md` §9](../ROADMAP.md)——没有扫进地毯下面的问题。

## 项目结构

```text
src/datasage/
├── kernel_capture.py   ★ 内核代理：iopub 四类捕获 → 仅 execute_result 入 TrustedValues
├── real_kernel.py        真实 jupyter_client 内核（user_expressions 绑定、error 断 cell）
├── restricted.py       ★ 受限 DSL——门禁与强制执行共用的单一白名单
├── answer.py           ★ 幻觉数值校验器（归一化 / 容差 / 派生链审计）
├── calibration.py      ★ 60 例自检标定集：双 0%
├── attribution.py        LMDI / Shapley / naive 顺序伪影对照组
├── profiler.py           CSV 画像、采样画像、路由决策（>100MB → DuckDB）
├── pushdown.py           DuckDB 下推，走同一可信协议
├── sandbox_pool.py       容器热池（离线 Fake 默认回退）
├── docker_pool.py        Docker 热池：WARM/COLD 实测延迟 + 隔离验证
├── llm.py                免费档端点客户端（Nemotron、zen 白名单）+ ScriptedLLM 替身
├── agent.py            ★ GroundedAgent：规划 → 门禁 → 执行 → 作答 → 校验 → 重试
├── harness.py            评测三件套：exact-match + 幻觉率 + on/off 消融
├── evalset.py            31 题业务评测集（gold 由内核计算）
├── dabstep.py            Adyen DABstep 接入 + 规则基线
└── cli.py                Typer CLI：demo / ask / profile / attribute / dabstep
```

★ = 承载核心论点的模块。

## 开发

```bash
uv run pytest -q                                      # 全套件
uv run pytest -m "not docker and not real_kernel"     # 纯离线快速回路
uv run ruff check .                                   # lint（line-length 100）
uv run datasage demo                                  # 每次提交前的 EXIT 0 门禁
```

建议先读的招牌断言：`test_validator_zero_false_rates_on_calibration` ·
`test_stream_is_not_trusted` ·
`test_fake_real_trusted_set_equivalence_on_gmv_code` ·
`test_naive_order_artifact_exists`。
主分支与 PR 的代码变更会运行 Ruff、离线测试和演示。仅修改文档时跳过。

工程规约与架构不变量见 [`AGENTS.md`](../AGENTS.md)；分阶段开发日志见 [`ROADMAP.md`](../ROADMAP.md)。

## 当前状态

**v1.0** 已打 tag（`a151d22`，2026-08-26）。Phase A–E 全部完成：真内核、Docker 池、
真模型闭环、DuckDB 下推、评测集与报告。Phase F（多轮追问 / MCP server 化 / gVisor）
已在路线图中勾画。

## 许可证

[MIT](../LICENSE)
