# 业务风评测集报告（Phase E-lite）

- 规模: 31 题（GMV/留存/转化等业务口径），gold 由内核计算而非人工拍定；
- exact-match 免 LLM-judge（归一化后精确比对）；幻觉数值率按题均计；
- OFF 臂模拟「美化」幻觉注入（×1.07），ON 臂走 AnswerValidator 硬门禁；
- agent 臂 = ScriptedLLM 驱动真 GroundedAgent 流水线（静态门禁→内核→校验器），与 scripted 臂统一口径。

| 配置 | 题数 | exact match | 题均幻觉数值 | 平均轮次 |
|---|---|---|---|---|
| validator OFF | 31 | 0% | 1.00 | 1.00 |
| validator ON | 31 | 100% | 0.00 | 1.00 |
| validator ON（agent 臂） | 31 | 100% | 0.00 | 1.00 |

> ON 臂 exact-match 100% vs OFF 臂 0%；OFF 臂幻觉数 1.00 vs ON 臂 0.00；agent 臂 exact-match 100%。
> 复现: `python -c "from datasage.evalset import render_report;print(render_report())"`（离线确定性）。

## 真模型消融（§9.1-1，2026-08-26）

- 模型: `nemotron-3-ultra-free`（opencode zen 免费档，官方价目表核实 $0；
  key 走 `OPENCODE_API_KEY` 环境变量，未入库）；temperature=0.2，串行单进程；
- 协议: 31 题 × validator OFF/ON 双臂，planner 与 answer 均由真模型驱动
  （`harness.run_real_ablation`），任务命名空间整体作 bootstrap 种子
  （seed 不入可信集，结论必须经本轮内核 execute_result 才可被答案引用）；
- transcripts: `runs/real_ablation/transcripts_{on,off}.jsonl`（gitignore，
  含每题生成代码/答案/拒答轨迹，是 §9.1-2 标定集扩容的语料来源）。

| 配置 | 题数 | agent 放行 | exact match | 幻觉数值总数 | 平均轮次 | episode 失败 |
|---|---|---|---|---|---|---|
| 真模型 OFF（无校验器） | 31 | 31（100%） | 30（96.8%） | **1** | 1.00 | 0 |
| 真模型 ON（校验器硬门禁） | 31 | 30（96.8%） | 29（93.5%） | **0** | 1.03 | 1 |

### 关键实录

1. **同源滑点，只有架构拦住了**（price-with-tax）：两臂的模型都在答案里引用了
   题干中的「税率 13%」——该数字是 seed、从未进入可信集。OFF 臂原样发给用户
   （幻觉数值总数里唯一的那个 1 就来自这里）；ON 臂被 AnswerValidator 拒答
   （`未匹配=['13%']`），带原因重试后第二轮改用内核产物干净放行。**提示词约束
   不住的滑点真实存在；可信源边界 + 校验器把它变成了可拦截、可审计的事件。**
2. **grounding 保证出处，不保证公式对**（inventory-turnover）：两臂一致地把
   任务预演变量 `turnover=4.0` 误解为年度周转而除以 12（答 0.333…，gold 为
   月度口径 4.0）。两臂数字都有出处、校验器放行正确——exact-match 如实记错。
   架构管「每个数字有没有出处」，业务公式正确性是 planner 能力问题。
3. **诚实表述形态全数放行**：真模型的浮点尾数渲染（`1250000.0`）、全精度浮点
   引用（`24.03846153846154`）、CJK 无空格（`为0.034。`）、裸比率（`0.072`）、
   百分比渲染（`27.55%`）在 ON 臂全部通过——这些形态已进标定集 good-real-*。
4. **episode 失败根因**（wow-growth，ON 臂唯一失败）：reasoning 风格模型有时
   在代码围栏前输出长篇分析散文，`extract_fenced_code` 回退取原文 → 静态门禁
   拒绝；max_tokens=1024 下散文可能截断加剧。单题复跑第 2 次尝试即成功
   （重试链有效）。后续待办：planner 调用提高 token 预算 / prompt 再收紧。

### 与 scripted 臂的关系

scripted 臂（上表）演示机制：OFF 臂人为注入 ×1.07 美化展示「若无护栏会怎样」。
真模型 OFF 臂则说明：指令遵循良好的模型多数时候不需要救援——但 31 题里的那
1 次滑点恰好证明救援必须在架构层而不是祈祷里。消融结论：**ON 臂以 ~3 个百分点
exact-match 的代价（1 题 episode 失败 + 1 题多一轮重试）换取零无出处数字出仓**。

> 免责口径：免费档模型限时推广随时可能下线，本节数字绑定模型 ID 与日期；
> 复现需自行配置 `OPENCODE_API_KEY` 后运行 `harness.run_real_ablation`。
