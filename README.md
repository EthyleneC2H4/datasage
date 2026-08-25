# DataSage —— 沙箱数据分析 Agent：让答案里的每个数字都有出处（grounded answers MVP）

> 面试 30 秒版：数据分析 Agent 最大的事故不是答错，是**把编的数字说得像真的一样**
> （×1.07「美化」、凭空占比、张冠李戴的口径）。DataSage 把「可信」做成**架构约束**而不是
> 提示词约定：只有内核 `execute_result` 绑定的变量进入可信集合；最终答案里的每个数字
> 必须命中可信集，或可追溯为可信值的算术组合（派生链审计）——否则拒答并触发重试。
> 校验器自身可靠性由 **50 例标定集**量化：误报率 0%、漏报率 0%。
> 全程离线确定性（FakeKernel/FakeSandbox），真实 Jupyter 内核与 Docker 沙箱位已预留接口。

```bash
uv sync && uv run pytest -q        # 全部测试离线通过
uv run datasage demo               # 六幕演示，EXIT 0 即通过
uv run datasage profile data.csv   # 数据画像 + 路由决策
uv run datasage attribute          # 波动归因三方法对照
```

## 为什么是这个项目：kill 幻觉数字

LLM 分析数据的典型失败链：内核算对了 → 答案渲染时模型「顺手」改写数字
（凑整、美化、口径漂移）。现有做法靠提示词「请勿修改数字」——那是祈祷。
DataSage 的立场：

1. **可信源边界 = 架构边界**。iopub 四类消息里，只有 `execute_result` 进入
   `TrustedValues`；`stream`（print/stdout）永远不入可信集——print 出来的字符串
   未经结构化解析，恰是幻觉温床。校验器不信任任何 prompt 里出现过数字的来源。
2. **答案侧守门**。`AnswerValidator` 对答案文本逐个提取数字（支持千分位/货币符号/
   百分号/科学计数法），归一化后比对可信集；不中则在 ≤3 个可信值的四则组合 +
   百分比换算里找**派生链**（组合式记入审计日志）；仍不中 → 拒答 → 重试。
3. **护栏自身要有数字**。「有护栏」不如「护栏误报率/漏报率已知」高一个置信级：
   50 例标定集（25 应放行 / 25 应拦截）实测双 0%（见 `datasage/calibration.py`）。

## 威胁模型（MVP 边界，诚实口径）

| # | 攻击面 | MVP 处置 | 明确不管 |
|---|--------|----------|----------|
| a | 原始数据进 prompt 泄隐私 | 画像摘要 + 采样 head，行数据不出本机边界 | 多租户隔离 |
| b | 答案数字被改写 | 可信集 + 派生链 + ε 容差校验，拦截即拒答重试 | 语义级篡改（口径替换但数值巧合合法） |
| c | 代码执行副作用 | FakeKernel ast 白名单（四则 + 已知变量），error 后断 cell | 真 Docker 沙箱逃逸（接口已对齐 acquire/release） |
| d | 归因结论拍脑袋 | LMDI 无残差恒等式 / Shapley 效率公理 / naive 顺序伪影对照 | 因果推断（相关≠因果在 README 声明） |

## 模块地图

```
src/datasage/
├── kernel_capture.py   ★ 内核代理：iopub 四类消息捕获 → execute_result 才入可信集
│                         （FakeKernel = ast 白名单微型求值器；换 jupyter_client 只改本模块）
├── answer.py           ★ 幻觉数值校验器：归一化协议 / 相对容差 ε=1e-6 / 派生链审计
├── calibration.py      ★ 50 例自检标定集：量化校验器的误报率/漏报率（双 0%）
├── attribution.py        LMDI 加法分解（Σcᵢ=Y₁−Y₀ 无残差）/ Shapley 全排列精确枚举 /
│                         naive_sequential 顺序伪影对照组
├── profiler.py           stdlib csv 画像 + 大表路由（>100MB 估算切 DuckDB 下推）
├── sandbox_pool.py       容器热池 mini（WARM 180ms vs COLD 2400ms，P50/P95 口径不变）
└── harness.py            评测三件套：exact-match 免 LLM-judge + 幻觉数值率 + on/off 消融
```

## 关键设计取舍（面试追问点）

- **为什么是 kernel proxy 而不是 CodeAct？** CodeAct 让模型自由写代码再读输出，
  数字从 stdout 回流时已经失去结构。kernel proxy 反过来：变量绑定发生在内核侧，
  校验器只信结构化的 `execute_result` 消息——信任的建立点前移到协议层，
  而不是事后用另一个 LLM 去「检查」另一个 LLM（那只是把幻觉问题换个位置）。
- **百分号双语义**：`24%` 同时给 `[0.24, 24]` 两组候选值——刻意用小概率漏报风险
  换误报率下降的取舍，由标定集兜底量化。
- **相对容差而非绝对容差**：ε=1e-6 相对口径，容忍浮点求和顺序漂移（125 万量级 ±1.25），
  标定集专门放了 Δ=11 元必拦、Δ=0.0625 必过的边界样本。
- **exact-match 免 LLM-judge**：评测端同样不信 LLM 判官，归一化后精确比对。

## 测试

```bash
uv run pytest -q   # 内核捕获 8 / 校验器 13 / 标定集 4 / 归因 8 / 画像·热池·harness 11
```

招牌断言：`test_validator_zero_false_rates_on_calibration`（50 例双 0%）、
`test_stream_is_not_trusted`（print 不入可信集）、
`test_naive_order_artifact_exists`（同一数据换顺序 naive 归因翻转）。

## 路线图（W1+）

- W1：FakeKernel → `jupyter_kernel_manager`；FakeSandbox → Docker/OrbStack 池
      （`acquire/release` 接口已对齐，延迟统计口径不变）
- W2：DuckDB 下推路径实装（当前为路由决策演示）；派生链上限 max_combo 可配置化
- W3：真实模型接入走 NVIDIA 免费托管 Nemotron 端点（OpenAI-compatible，
      key 从环境变量读取；本项目一切资源免费，无付费 API）

MIT License.
