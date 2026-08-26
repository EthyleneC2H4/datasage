# AGENTS.md —— DataSage 工程规约（改代码前必读）

## 架构不变量（破坏任何一条 = 设计倒退）

1. **可信源边界**：`TrustedValues.register_from` 只收 `execute_result` 消息。
   `stream` / `display_data` / `error` 永远不入可信集——这是本项目的存在理由，
   任何「方便起见把 print 也收进来」的改动都是方向性错误。
2. **校验器口径**：答案中每个数字必须 ∈ 可信集，或 ∈ 可信值的算术派生闭包
   （≤max_combo 个值的四则组合 + a/b*100 百分比换算），组合式写入
   `Verdict.derivations` 审计日志。容差 = 相对口径
   `abs(a-b) <= eps * max(1, abs(b))` + 显示精度舍入容差
   `rounding_slack(tok)`（±0.5·10^(-小数位)·单位，`53.8%`→0.0005、
   `24.04`→0.005、整数→0.5、科学计数法→0）；派生链比对保持严格 ε 不加 slack。
3. **归一化协议**：千分位/货币符号/单位剥离后取 float；`%` 结尾 → v/100；
   `candidate_values` 对 `%` 给 `[v/100, v]` 双语义、对裸数给 `[v, v/100]`
   双语义，EPS 去重。数字提取带 ASCII 前置守卫（标识符里的 "Q2"/"v1.2"
   不提取）。年份上下文豁免口径（已实装，勿放宽）：仅 19xx/20xx 纯整数且
   **紧跟「年」**才豁免——「2024 元」「目标 2030」照常校验，
   bad-year-guard-* 三例守卫钉死。改动前先跑标定集。
4. **error 断 cell**：FakeKernel 出错行产生 error 消息后 break，后续语句不执行、
   不入命名空间——对应真实内核行为，别改成「跳过错误继续执行」。
5. **归因恒等式**：LMDI 必须满足 Σcᵢ = Y₁−Y₀（残差≈0）；
   Shapley 必须满足效率公理 Σφᵢ = F(after)−F(before)；naive_sequential 只作
   对照组存在，不得「修复」它的顺序伪影——那是演示素材。
6. **模板渲染传原始浮点**：`answer_template.format(**namespace)`，格式化交给
   模板 format spec；禁止先渲染成字符串再二次格式化。

## 标定集纪律

- `build_cases()` 保持 30 应放行 / 30 应拦截对称（§9.1-2 起含真模型实录语料样例）；新增校验器能力必须先加 case 再改实现。
- 边界样本口径：125 万量级 ε=1e-6 → 容差 ±1.25 元；Δ=0.0625 放行、Δ=11 拦截、
  Δ=1（650001 vs 650000）拦截。舍入容差边界：`24.06` vs 真值 24.038461 必拦
  （差 0.0115 > ±0.005）、`24.04` 放行；`53.8%` vs 0.538461 放行（±0.0005）、
  `32.7%` vs 0.2968 必拦。改容差逻辑先心算这批边界再跑
  `test_validator_zero_false_rates_on_calibration`。

## 确定性与离线

- 一切测试与 demo 离线确定性：无网络、无随机、无时间依赖（沙箱延迟为固定演示值；
  真内核/Docker 测试按环境自动 skip，不破坏离线路径）。
- 真实模型接入只走核实过 $0 的免费档端点：NVIDIA 托管 Nemotron，或
  opencode zen 免费模型白名单 `llm.ZEN_FREE_MODELS`（OpenAI-compatible，
  key 只从环境变量 NVIDIA_API_KEY / OPENCODE_API_KEY 读取）；**禁止任何
  付费 API**。zen 白名单是结构性门禁——付费 ID 在 client 构造期即拒绝；
  新增 ID 必须先复核官方价目表再入列（免费档多为限时推广，随时可能到期）。

## 工程约定

- Python ≥3.11，src 布局，uv 管理；核心 deps 仅 typer/rich，集成依赖一律
  optional extras（kernel= jupyter_client/ipykernel、sandbox=docker SDK、
  pushdown=duckdb），dev group 全装保证测试可跑；pandas 仅 dev group 作基准对照。
- 受限 DSL 白名单单一来源在 `restricted.py`：FakeKernel 强制执行与 agent 静态门禁
  共用，改白名单必须同时过两边的攻击面测试。
- ruff：line-length=100，select=["E","F","I","W"]；pytest 全绿 + demo EXIT 0 才可提交。
- CLI 用 Typer（必须保留 `@app.callback()` 组回调）+ rich 输出；
  rich 会把方括号当样式标签，输出含 `[...]` 字面量时用 `markup=False` 或换写法。
