# AGENTS.md —— DataSage 工程规约（改代码前必读）

## 架构不变量（破坏任何一条 = 设计倒退）

1. **可信源边界**：`TrustedValues.register_from` 只收 `execute_result` 消息。
   `stream` / `display_data` / `error` 永远不入可信集——这是本项目的存在理由，
   任何「方便起见把 print 也收进来」的改动都是方向性错误。
2. **校验器口径**：答案中每个数字必须 ∈ 可信集，或 ∈ 可信值的算术派生闭包
   （≤max_combo 个值的四则组合 + a/b*100 百分比换算），组合式写入
   `Verdict.derivations` 审计日志。容差一律相对口径
   `abs(a-b) <= eps * max(1, abs(b))`。
3. **归一化协议**：千分位/货币符号/单位剥离后取 float；`%` 结尾 → v/100；
   `candidate_values` 对 `%` 给 `[v/100, v]` 双语义、对裸数给 `[v, v/100]`
   双语义，EPS 去重。数字提取带 ASCII 前置守卫（标识符里的 "Q2"/"v1.2"
   不提取）；已知局限：年份等裸数字上下文（"2024 年"）仍会被当主张校验，
   语义级上下文识别属 W2+ 工作。改动前先跑标定集。
4. **error 断 cell**：FakeKernel 出错行产生 error 消息后 break，后续语句不执行、
   不入命名空间——对应真实内核行为，别改成「跳过错误继续执行」。
5. **归因恒等式**：LMDI 必须满足 Σcᵢ = Y₁−Y₀（残差≈0）；
   Shapley 必须满足效率公理 Σφᵢ = F(after)−F(before)；naive_sequential 只作
   对照组存在，不得「修复」它的顺序伪影——那是演示素材。
6. **模板渲染传原始浮点**：`answer_template.format(**namespace)`，格式化交给
   模板 format spec；禁止先渲染成字符串再二次格式化。

## 标定集纪律

- `build_cases()` 保持 25 应放行 / 25 应拦截对称；新增校验器能力必须先加 case 再改实现。
- 边界样本口径：125 万量级 ε=1e-6 → 容差 ±1.25 元；Δ=0.0625 放行、Δ=11 拦截、
  Δ=1（650001 vs 650000）拦截。改容差逻辑先心算这批边界再跑
  `test_validator_zero_false_rates_on_calibration`。

## 确定性与离线

- 一切测试与 demo 离线确定性：无网络、无随机、无时间依赖（沙箱延迟为固定演示值）。
- 真实模型接入只走 NVIDIA 免费托管 Nemotron 端点（OpenAI-compatible，
  key 从环境变量读取）；**禁止任何付费 API**。

## 工程约定

- Python ≥3.11，src 布局，uv 管理；deps 仅 typer/rich。
- ruff：line-length=100，select=["E","F","I","W"]；pytest 全绿 + demo EXIT 0 才可提交。
- CLI 用 Typer（必须保留 `@app.callback()` 组回调）+ rich 输出；
  rich 会把方括号当样式标签，输出含 `[...]` 字面量时用 `markup=False` 或换写法。
