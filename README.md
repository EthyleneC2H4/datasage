# DataSage —— 沙箱数据分析 Agent：让答案里的每个数字都有出处（grounded answers）

> 面试 30 秒版：数据分析 Agent 最大的事故不是答错，是**把编的数字说得像真的一样**
> （×1.07「美化」、凭空占比、张冠李戴的口径）。DataSage 把「可信」做成**架构约束**而不是
> 提示词约定：只有内核 `execute_result` 绑定的变量进入可信集合；最终答案里的每个数字
> 必须命中可信集，或可追溯为可信值的算术组合（派生链审计）——否则拒答并触发重试。
> 校验器自身可靠性由 **60 例标定集**量化：误报率 0%、漏报率 0%。
> 双轨制：FakeKernel/FakeSandbox 离线确定性路径永远保留；真 Jupyter 内核、Docker
> 沙箱池、DuckDB 下推、Nemotron 真 LLM 闭环均已实装。

```bash
uv sync && uv run pytest -q        # 全部测试离线通过（真内核/Docker 测试按环境自动启用）
uv run datasage demo               # 六幕演示，EXIT 0 即通过
uv run datasage ask "总 GMV 是多少？" --offline   # grounded agent：拒答→重试→放行全记录
uv run datasage profile data.csv   # 数据画像 + 路由决策
uv run datasage attribute          # 波动归因三方法对照

# 可选集成 extra（核心依赖保持 typer/rich）
uv sync --extra kernel --extra sandbox --extra pushdown
# 真模型闭环（免费端点，key 只从环境变量读）：
# export NVIDIA_API_KEY=...   && uv run datasage ask "..." --no-offline
# export OPENCODE_API_KEY=... && uv run datasage ask "..." --no-offline --backend zen  # 免费白名单
```

## 为什么是这个项目：kill 幻觉数字

LLM 分析数据的典型失败链：内核算对了 → 答案渲染时模型「顺手」改写数字
（凑整、美化、口径漂移）。现有做法靠提示词「请勿修改数字」——那是祈祷。
DataSage 的立场：

1. **可信源边界 = 架构边界**。iopub 四类消息里，只有 `execute_result` 进入
   `TrustedValues`；`stream`（print/stdout）永远不入可信集——print 出来的字符串
   未经结构化解析，恰是幻觉温床。校验器不信任任何 prompt 里出现过数字的来源。
2. **代码侧门禁**。LLM 生成的分析代码先过受限子集 AST 白名单
   （禁 import/属性访问/lambda/f-string/循环语句，调用仅限 8 个安全内建），
   不可信代码永不直接入内核——dunder 链逃逸与 `open`/`exec` 无从构造。
3. **答案侧守门**。`AnswerValidator` 对答案文本逐个提取数字（支持千分位/货币符号/
   百分号/科学计数法），归一化后比对可信集；不中则在 ≤3 个可信值的四则组合 +
   百分比换算里找**派生链**（组合式记入审计日志）；仍不中 → 拒答 → 重试
   （失败原因回传模型）。容差含两类诚实豁免：相对 ε=1e-6 浮点噪声 +
   按答案自身显示精度的舍入容差（±0.5·末位单位）——篡改仍必拦，由标定集守卫钉死。
4. **护栏自身要有数字**。「有护栏」不如「护栏误报率/漏报率已知」高一个置信级：
    60 例标定集（30 应放行 / 30 应拦截，含真模型实录语料）实测双 0%（见 `datasage/calibration.py`）。

## 威胁模型（MVP 边界，诚实口径）

| # | 攻击面 | MVP 处置 | 明确不管 |
|---|--------|----------|----------|
| a | 原始数据进 prompt 泄隐私 | 画像摘要 + 采样 head（大表走采样画像），行数据不出本机边界 | 多租户隔离 |
| b | 答案数字被改写 | 可信集 + 派生链 + ε/舍入容差校验，拦截即拒答重试 | 语义级篡改（口径替换但数值巧合合法） |
| c | 代码执行副作用 | 受限 DSL 静态门禁 + FakeKernel ast 白名单 + Docker 无网络只读沙箱（实测隔离有测试） | gVisor 级内核逃逸 |
| d | 归因结论拍脑袋 | LMDI 无残差恒等式 / Shapley 效率公理 / naive 顺序伪影对照 | 因果推断（相关≠因果在 README 声明） |

## 模块地图

```
src/datasage/
├── kernel_capture.py   ★ 内核代理：iopub 四类消息捕获 → execute_result 才入可信集
│                         （FakeKernel = 受限 DSL 微型求值器）
├── real_kernel.py        jupyter_client 真内核（datasage[kernel]）：user_expressions
│                         结构化变量绑定；error 断 cell 对齐；超时 interrupt→重启链
├── restricted.py       ★ 受限分析子集单一来源：静态门禁 = 替身强制执行 = 同一份白名单
├── answer.py           ★ 幻觉数值校验器：归一化协议 / 相对 ε + 显示精度舍入容差 /
│                         ≤3 值派生链审计 / 年份上下文识别
├── calibration.py      ★ 60 例自检标定集：量化误报率/漏报率（双 0%，30/30 对称）
├── attribution.py        LMDI 加法分解（Σcᵢ=Y₁−Y₀ 无残差）/ Shapley 全排列精确枚举 /
│                         naive_sequential 顺序伪影对照组
├── profiler.py           stdlib csv 画像 + 大表路由（>100MB 切 DuckDB 下推）
│                         + profile_csv_sampled 大表采样画像（不全量驻留）
├── pushdown.py           DuckDB 下推实装：画像 schema 机械翻译列裁剪+聚合 SQL，
│                         结果以 execute_result 等价物登记进 TrustedValues
├── bench_duckdb.py       >100MB 合成基准：pandas 全量 vs duckdb 下推（子进程峰值内存）
├── sandbox_pool.py       容器热池 mini（FakeSandbox，离线默认回退）
├── docker_pool.py        Docker 热池（datasage[sandbox]）：WARM/COLD 实测延迟 + 无网络/
│                         只读挂载隔离验证
├── llm.py                免费档端点：NVIDIA Nemotron + opencode zen 免费白名单
│                         （付费 ID 构造期即拒；urllib 零依赖）+ ScriptedLLM 替身
├── agent.py            ★ GroundedAgent：planner → 静态门禁 → 内核执行 → answer →
│                         AnswerValidator 硬门禁 → 拒答带原因重试
├── harness.py            评测三件套：exact-match 免 LLM-judge + 幻觉数值率 + on/off 消融
└── evalset.py            业务风评测集（31 题）：gold 由内核计算而非人工拍定
```

## 关键设计取舍（面试追问点）

- **为什么是 kernel proxy 而不是 CodeAct？** CodeAct 让模型自由写代码再读输出，
  数字从 stdout 回流时已经失去结构。kernel proxy 反过来：变量绑定发生在内核侧，
  校验器只信结构化的 `execute_result` 消息——信任的建立点前移到协议层，
  而不是事后用另一个 LLM 去「检查」另一个 LLM（那只是把幻觉问题换个位置）。
- **百分号双语义**：`24%` 同时给 `[0.24, 24]` 两组候选值——刻意用小概率漏报风险
  换误报率下降的取舍，由标定集兜底量化。
- **容差的两种诚实豁免**：ε=1e-6 相对口径容忍浮点求和顺序漂移；
  舍入容差 ±0.5·10^(-显示小数位)·单位 容忍模板格式化（`53.8%` 是 0.538461… 的诚实
  渲染）。两者都由 bad guard 样本钉死不放走篡改（差 11 元必拦、差 1 分必拦）。
- **受限 DSL 单一来源**：静态门禁（agent 生成代码入真内核前）与替身强制执行
  （FakeKernel）共用同一份白名单——两套规则必然漂移，一份规则才能测试钉死。
- **下推结果走同一可信协议**：DuckDB 查询结果以 execute_result 等价物登记——
  「内核算的数」与「下推查的数」在校验器眼里无差别，可信源边界不因引擎松动。
- **exact-match 免 LLM-judge**：评测端同样不信 LLM 判官，归一化后精确比对。

## 沙箱延迟（Phase B 实测）

| 口径 | 固定演示值（Fake） | 实测（Docker Desktop 28.5.1 / macOS arm64） |
|---|---|---|
| WARM（热池取出+健康确认 exec） | 180 ms | p50 ≈ 50–56 ms |
| COLD（create+start+首次 exec 就绪） | 2400 ms | 中位 ≈ 210–295 ms |

统计全部来自真实 acquire 序列（`docker_pool.stats()`）；无 Docker 环境自动回退 Fake 路径。

## 大文件基准（Phase D，docs/benchmark_duckdb.md）

500 万行 / 131 MB 确定性合成 CSV，净额分组聚合：
**pandas 全量 1.05 s / 541 MB 峰值 vs duckdb 下推 0.29 s / 126 MB**（3.6× 快、4.3× 省内存；
duckdb threads=4 + memory_limit=512MB 受控配置，列类型由画像 schema 机械翻译）。

## 评测三件套（docs/eval_report.md）

31 题业务风评测集（GMV/留存/转化/毛利/CAC/ROI 等口径，gold 由内核计算）：
validator ON 臂 exact-match 100% / 题均幻觉 0.00；OFF 臂（×1.07 美化注入）
exact-match 0% / 题均幻觉 1.00。离线确定性可复现。

## 测试

```bash
uv run pytest -q   # 全套件（有 Docker daemon 约 34s 额外耗时；无: 5 项按设计 skip）
                   # 覆盖：内核捕获 / 真内核等价性 / 校验器 / 标定集 / 归因 /
                   # 画像·热池·harness / 下推 / Docker 池 / 受限DSL / agent / CLI / 评测集

# marker 分层（§9.2-15）：按需收窄回路
uv run pytest -m "not docker"                       # 跳过 Docker 池测试（省约 34s）
uv run pytest -m "not docker and not real_kernel"   # 纯离线快速回路（秒级）
uv run pytest tests/test_calibration.py::test_validator_zero_false_rates_on_calibration
```

招牌断言：`test_validator_zero_false_rates_on_calibration`（60 例双 0%）、
`test_stream_is_not_trusted`（print 不入可信集）、
`test_fake_real_trusted_set_equivalence_on_gmv_code`（fake/real 可信集口径一致）、
`test_naive_order_artifact_exists`（同一数据换顺序 naive 归因翻转）。

## 路线图

已完成（详见 ROADMAP.md 进度区）：真内核接入 ✅ / Docker 沙箱池实测 ✅ /
DuckDB 下推+基准 ✅ / 受限 DSL+Agent 离线闭环 ✅ / 评测集扩展 ✅。

v1.0 封版门禁已全清（2026-08-26）：真模型消融完成——nemotron-3-ultra-free
31 题 × OFF/ON 双臂，ON 臂幻觉 0、OFF 臂漏出 1 个无出处数字被 ON 臂拦截
（实录见 `docs/eval_report.md` 真模型节）；标定集 60 例含真模型实录语料。
剩 README 终版核对与 `git tag v1.0`。

MIT License.
