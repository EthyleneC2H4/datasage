# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目定位

DataSage：沙箱数据分析 Agent，核心目标是**让答案里的每个数字都有出处**。可信是架构约束而非提示词约定——只有内核 `execute_result` 进入可信集合；答案中每个数字必须命中可信集或可追溯为可信值的算术派生链，否则拒答并带原因重试。校验器可靠性由 60 例标定集量化（误报/漏报双 0%，含真模型语料样例）。

## 文档地图（按序阅读）

1. `AGENTS.md` —— **工程规约与架构不变量，改代码前必读**，以下「硬约束」的完整版以其为准；
2. `ROADMAP.md` —— Phase 进度、勾选状态、待办清单（§9）、新会话上手清单（§6）；
3. `docs/benchmark_duckdb.md` / `docs/eval_report.md` —— 实测数字的唯一出处。

## 常用命令

```bash
uv sync                                                  # 安装依赖（dev group 默认装齐，测试可跑）
uv sync --extra kernel --extra sandbox --extra pushdown  # 真内核/Docker/DuckDB 集成 extras

uv run pytest -q                                         # 全套件（无 Docker daemon: 143 passed + 17 deselected，按设计降级）
uv run pytest tests/test_calibration.py -q               # 单文件
uv run pytest tests/test_calibration.py::test_validator_zero_false_rates_on_calibration   # 单测试
uv run pytest -m "not docker and not real_kernel"        # 纯离线路径（Docker 测试约拖慢 34s）

uv run ruff check .                                      # lint：line-length=100，select=["E","F","I","W"]

uv run datasage demo                                     # 六幕演示，EXIT 0 才可提交（第④幕 = 标定集双 0% 表格）
uv run datasage ask "总 GMV 是多少？" --offline           # grounded agent 拒答→重试→放行确定性演示
uv run datasage profile data.csv                         # 数据画像 + 大表路由决策
uv run datasage attribute                                # LMDI/Shapley/naive 三方法归因对照

# 真模型闭环（免费端点，禁止付费 API）：key 只从环境变量读
export NVIDIA_API_KEY=... && uv run datasage ask "..." --no-offline
export OPENCODE_API_KEY=... && uv run datasage ask "..." --no-offline --backend zen
```

提交前门禁：`pytest` 全绿 + `datasage demo` EXIT 0 + ruff 通过。

## 架构大图

数据流是一条**信任流水线**，每一步都有独立模块和测试钉死：

```
问题 → GroundedAgent (agent.py)
  ├─ planner LLM：画像摘要 + 问题 → 受限 DSL 分析代码
  ├─ restricted.validate_code() 静态 AST 门禁（不可信代码永不直接入内核）
  ├─ Session.run() 内核执行（kernel_capture.py）
  │    ├─ FakeKernel：离线默认，受限 DSL 微型求值器（确定性）
  │    └─ RealKernel（real_kernel.py）：jupyter_client，user_expressions 变量绑定，
  │       error 断 cell，超时 interrupt→重启链
  │         ↓ iopub Msg 四类（stream / execute_result / error / display_data）
  │    TrustedValues.register_from：仅 execute_result 入可信集 ★ 本项目的存在理由
  ├─ answer LLM：输入=可信变量名清单 → 模板化答案（模板渲染传原始浮点，禁二次格式化）
  └─ AnswerValidator (answer.py) 硬门禁：
       提取每个数字 → 归一化（千分位/货币/% 双语义候选）→ ∈可信集？
       → 否则 ≤max_combo(3) 个可信值的四则派生闭包 + 百分比换算（组合式写入 Verdict.derivations 审计）
       → 仍不中 → 拒答（未匹配数字+原因回传模型）→ 重试循环
```

跨模块的关键机制：

- **受限 DSL 单一来源**（`restricted.py`）：同一份白名单同时供 FakeKernel 强制执行与 agent 静态门禁使用。改白名单必须同时过两边的攻击面测试。
- **下推同协议**（`pushdown.py`）：DuckDB 聚合结果以 execute_result 等价物登记进同一个 TrustedValues——换引擎不松动可信源边界。
- **容差两种诚实豁免**（`answer.py`）：相对 ε=1e-6（浮点求和顺序漂移）+ `rounding_slack` 显示精度舍入容差（±0.5·末位单位，`53.8%` 是 0.538461 的诚实渲染）；派生链比对保持严格 ε 不加 slack。
- **标定集**（`calibration.py`）：60 例（30 应放行 / 30 应拦截）自检误报率/漏报率，招牌断言 `test_validator_zero_false_rates_on_calibration`；§9.1-2 起含 nemotron 实录语料样例。
- **归因恒等式**（`attribution.py`）：LMDI Σcᵢ=Y₁−Y₀ 无残差；Shapley 效率公理；naive_sequential 的顺序伪影是刻意对照组，不得「修复」。

## 硬约束（违反任何一条 = 设计倒退，详见 AGENTS.md）

1. **可信源边界**：`TrustedValues.register_from` 只收 `execute_result`；stream/display_data/error 永不入可信集。「方便起见把 print 也收进来」类改动都是方向性错误。
2. **标定集纪律**：新增校验器能力必须**先加 case 再改实现**，保持 30/30 对称；改容差逻辑先心算 AGENTS.md 里的边界样本口径，再跑双 0% 测试。
3. **error 断 cell**：出错行后不执行、不入命名空间（对齐真实内核），不得改成跳过错误继续执行。
4. **免费红线**：禁止一切付费 API；真模型只走核实过 $0 的端点（NVIDIA 免费托管 Nemotron，或 opencode zen 免费白名单 `llm.ZEN_FREE_MODELS`——付费 ID 构造期即拒），key 仅环境变量读取（`NVIDIA_API_KEY` / `OPENCODE_API_KEY`），严禁写死或入库。
5. **离线确定性**：测试与 demo 无网络、无随机、无时间依赖；真内核/Docker 测试按环境自动 skip，不破坏离线路径；Fake 替身永远保留为默认路径（mock-first 双轨制）。
6. **依赖纪律**：核心 deps 仅 typer/rich；集成依赖一律 optional extras（kernel/sandbox/pushdown）；新增依赖须在 commit message 说明理由。
7. **提交纪律**：`git -c user.name="EthyleneC2H4" -c user.email="ethylene@users.noreply.github.com"`（全局 git 配置不同，勿直接 commit）；每 Phase 至少一个 commit；收工时更新 ROADMAP.md 勾选状态一并提交。
8. **CLI 约定**：Typer 必须保留 `@app.callback()` 组回调 + rich 输出；rich 会把 `[...]` 当样式标签，输出含方括号字面量时用 `markup=False` 或换写法。

## 其他须知

- Python ≥3.11，src 布局，uv 管理（`uv.lock` 入库）。
- `data/synth_5000000.csv`（131MB 合成基准数据）已 gitignore，可由 `bench_duckdb.py` 再生。
- v1.0 封版前的当前待办见 ROADMAP.md §9（剩 README 终版核对 + `git tag v1.0`；§9.1 已全清）。
