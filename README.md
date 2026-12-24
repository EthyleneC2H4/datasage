# DataSage

**English** · [简体中文](README.zh-CN.md) · [![CI](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml/badge.svg)](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml) · [MIT](LICENSE)

DataSage runs analyses in a sandbox and checks whether numbers in each answer can be traced to computed results.

## Can a grounded answer still be wrong?

A yearly total can be computed correctly and still be the wrong answer to a monthly question. The [31-question evaluation](docs/eval_report.md) tracks answer accuracy and numerical provenance separately.

| Experiment | Exact matches | Unsupported numbers |
| --- | --- | --- |
| Scripted agent, validation on | 31/31 | 0 |
| Live model, validation off | 30/31 | 1 |
| Live model, validation on | 29/31 | 0 |

One live episode failed with validation enabled. Run `uv run datasage demo` to explore the offline scripted experiment.

## Why DataSage

The most expensive failure mode in LLM data analysis is not a wrong answer — it is a
**fabricated number delivered with total confidence**: a ×1.07 "beautified" metric, an
invented market share, a figure copied from the prompt instead of computed from the data.
Asking the model nicely ("please don't alter the numbers") is prayer, not engineering.

DataSage makes trust a structural property of the pipeline:

1. **Trusted-source boundary.** Of the four Jupyter iopub message types, only
   `execute_result` bindings enter `TrustedValues`. Printed stdout (`stream`) is never
   trusted — unstructured text is precisely where hallucinations breed.
2. **Code-side gate.** LLM-generated analysis code must pass a restricted-subset AST
   whitelist (no imports, attribute access, lambdas, f-strings, or loop statements;
   calls limited to 8 safe builtins). Untrusted code never reaches the kernel —
   dunder-chain escapes and `open`/`exec` are unconstructible.
3. **Answer-side gate.** Every number in the final answer is extracted, normalized
   (thousand separators / currency / percent / scientific notation), and checked against
   the trusted set — or against an arithmetic **derivation chain** over ≤3 trusted values
   (audited combinationally). Anything unmatched → **reject with reasons → retry**.
4. **Guardrails with numbers.** A guardrail without measured error rates is a vibe.
   A 60-case calibration set (30 should-pass / 30 should-block, seeded with real-model
   transcripts) quantifies the validator at **0% false positives · 0% false negatives**.

### Caught on camera (real-model ablation, v1.0)

31 tasks × validator OFF/ON with `nemotron-3-ultra-free` (free tier) driving both
planner and answerer. Both arms cited **"the tax rate is 13%"** in their final answer —
a number from the task description that was never computed by the kernel, hence never
trusted:

| Arm | What happened |
|---|---|
| Validator **OFF** | Shipped `13%` straight to the user — the run's **only** hallucinated number |
| Validator **ON** | Rejected (`unmatched=['13%']`), retried with the reason fed back, answered cleanly from kernel output in round 2 |

Prompt constraints didn't stop the slip. The architecture turned it into an interceptable,
auditable event. Full transcript analysis: [`docs/eval_report.md`](docs/eval_report.md).

## Architecture

```mermaid
flowchart TD
    Q["❓ Question"] --> PL["Planner LLM<br/>(profile summary + question)"]
    PL --> G["Restricted-DSL static gate<br/>AST whitelist · single source of truth"]
    G --> K(["Kernel execution<br/>FakeKernel ⇄ real jupyter_client"])
    K -- "stream / display_data / error" --> X["⛔ never trusted"]
    K -- "execute_result only ★" --> TV[("TrustedValues")]
    TV -- "trusted variable names" --> AL["Answer LLM"]
    AL --> V{"AnswerValidator"}
    V -- "every number ∈ trusted set<br/>or ≤3-value derivation chain" --> OK["✅ grounded answer"]
    V -- "unmatched number" --> RJ["🚫 reject + reason"] -- retry --> AL
```

**Engines are interchangeable without loosening the boundary:** FakeKernel (offline,
deterministic), a real Jupyter kernel (`datasage[kernel]`), a Docker sandbox pool
(`datasage[sandbox]`), and DuckDB pushdown (`datasage[pushdown]`) all register results
through the same `execute_result`-equivalent protocol.

## Quick Start

```bash
git clone https://github.com/EthyleneC2H4/datasage.git
cd datasage
uv sync                        # core deps: typer + rich only
uv run pytest -q               # full suite; offline by design (extras auto-enable more)
uv run datasage demo           # six-act demo — EXIT 0 = pass (act ④ shows dual-0% calibration)
uv run datasage ask "What was total GMV?" --offline   # grounded agent, deterministic demo
uv run datasage profile data.csv                      # profiling + engine routing
uv run datasage attribute                             # LMDI / Shapley / naive comparison
```

<details>
<summary><b>Deterministic reject → retry → accept transcript</b> (real <code>ask --offline</code> output)</summary>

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

Round 1 tried `1774.6` (= truth × 1.07, the classic "beautification"). The validator
caught it, explained why, and the model recovered with the kernel-computed `1658.5`.
(CLI output is Chinese-first.)

</details>

### Optional integrations (extras keep the core lean)

```bash
uv sync --extra kernel --extra sandbox --extra pushdown
uv run pytest -q               # Docker / real-kernel tests activate when available
```

### Real-model loop — free endpoints only

DataSage has a hard **no-paid-API red line**: real models only through verified-$0
endpoints, keys read exclusively from environment variables.

```bash
export NVIDIA_API_KEY=...       # NVIDIA-hosted Nemotron (free endpoint)
uv run datasage ask "..." --no-offline

export OPENCODE_API_KEY=...     # opencode zen free tier — structurally whitelisted:
uv run datasage ask "..." --no-offline --backend zen   # paid model IDs rejected at construction
```

`llm.ZEN_FREE_MODELS` is a structural gate, not documentation: constructing a client
with any model ID outside the verified-free list raises immediately.

## Results

All numbers below are committed, reproducible artifacts — see
[`docs/eval_report.md`](docs/eval_report.md) and [`docs/benchmark_duckdb.md`](docs/benchmark_duckdb.md).

**Validator calibration** (60 cases, 30/30 symmetric, incl. real-model corpus):

| Cases | Should-pass accepted | Should-block blocked | False positives | False negatives |
|---|---|---|---|---|
| 60 | 30/30 | 30/30 | **0%** | **0%** |

**Business eval suite** (31 tasks, gold computed by the kernel — no human-pinned answers,
no LLM judge):

| Arm | Exact match | Avg hallucinated numbers/task | Rounds |
|---|---|---|---|
| Scripted, validator OFF (×1.07 injection) | 0% | 1.00 | 1.00 |
| Scripted, validator ON | 100% | 0.00 | 1.00 |

**Real-model ablation** (`nemotron-3-ultra-free`, 31 tasks × OFF/ON):

| Arm | Answers shipped | Exact match | Hallucinated numbers | Episode failures |
|---|---|---|---|---|
| OFF | 31 (100%) | 96.8% | **1** | 0 |
| ON | 30 (96.8%) | 93.5% | **0** | 1 |

ON trades ~3 points of exact match (one retry round + one transient episode failure)
for **zero unprovenanced numbers leaving the system**.

**Large-file benchmark** (5M rows / 131 MB synthetic CSV, grouped aggregation):

| Engine | Time | Peak memory |
|---|---|---|
| pandas full load | 1.05 s | 541 MB |
| DuckDB pushdown | 0.29 s (**3.6×**) | 126 MB (**4.3× less**) |

**Sandbox pool latency** (Docker Desktop 28.5.1 / macOS arm64): WARM p50 ≈ 50–56 ms,
COLD median ≈ 210–295 ms — measured from real acquire sequences, replacing fixed demo values.

**External anchor**: a rule-based code-gen baseline on [Adyen DABstep](https://huggingface.co/datasets/adyen/DABstep)
scores EM 30% on the dev split with **zero hallucinated numbers** — evidence the pipeline
runs on real, messy data, not just synthetic fixtures.

## Design Decisions Worth Stealing

- **Kernel proxy, not CodeAct.** With CodeAct, numbers flow back through stdout and have
  already lost their structure. Here, binding happens kernel-side; the validator trusts
  only structured `execute_result` messages. Trust is established at the protocol layer —
  not by using another LLM to double-check an LLM (which just relocates the hallucination).
- **Percent dual-semantics.** `24%` yields candidates `[0.24, 24]` — a deliberate trade of
  a small miss risk for fewer false blocks, quantified by the calibration set.
- **Two honest tolerance exemptions.** Relative ε=1e-6 absorbs float summation-order drift;
  display-precision rounding slack (±0.5 last-digit unit) accepts honest template rendering
  (`53.8%` is an honest rendering of 0.538461…). Guard cases pin both shut against tampering.
- **Single-source restricted DSL.** The agent's static gate and the FakeKernel's enforcement
  share one whitelist module — two rule sets always drift; one rule set can be tested shut.
- **Attribution identities as contracts.** LMDI satisfies Σcᵢ = Y₁−Y₀ with zero residual;
  Shapley satisfies efficiency. `naive_sequential` ships deliberately broken as a control —
  its order artifact is the demonstration material, so don't "fix" it.

## Honest Threat Model (MVP scope)

| Attack surface | Handled | Explicitly out of scope |
|---|---|---|
| Raw data leaking into prompts | Profile summaries + sampled heads; rows stay local | Multi-tenant isolation |
| Numbers rewritten in the answer | Trusted set + derivation chains + ε/slack tolerances | Semantic swaps where a wrong formula yields a coincidentally valid number |
| Code execution side effects | Restricted DSL + AST gate + networkless read-only Docker sandbox | gVisor-class kernel escapes |
| Attribution conclusions pulled from thin air | Identity-based decompositions + naive control group | Causal inference (correlation ≠ causation, by declaration) |

Known limitations and tech debt are tracked publicly in
[`ROADMAP.md` §9](ROADMAP.md) — nothing swept under the rug.

## Project Layout

```text
src/datasage/
├── kernel_capture.py   ★ kernel proxy: iopub capture → execute_result enters TrustedValues
├── real_kernel.py        real jupyter_client kernel (user_expressions binding, error-cuts-cell)
├── restricted.py       ★ restricted DSL — one whitelist shared by gate and enforcement
├── answer.py           ★ hallucinated-number validator (normalization, tolerances, derivations)
├── calibration.py      ★ 60-case self-check: dual 0% error rates
├── attribution.py        LMDI / Shapley / naive-sequential control
├── profiler.py           CSV profiling, sampling profiles, engine routing (>100MB → DuckDB)
├── pushdown.py           DuckDB pushdown via the same trusted-values protocol
├── sandbox_pool.py       container hot pool (offline fake default)
├── docker_pool.py        Docker hot pool: measured WARM/COLD latency, isolation tests
├── llm.py                free-tier clients (Nemotron, zen whitelist) + ScriptedLLM stand-in
├── agent.py            ★ GroundedAgent: plan → gate → execute → answer → validate → retry
├── harness.py            eval trio: exact-match + hallucination rate + on/off ablation
├── evalset.py            31-task business eval suite (kernel-computed gold)
├── dabstep.py            Adyen DABstep connector + rule-based baseline
└── cli.py                Typer CLI: demo / ask / profile / attribute / dabstep
```

★ = the modules that carry the thesis.

## Development

```bash
uv run pytest -q                                      # full suite
uv run pytest -m "not docker and not real_kernel"     # pure-offline fast path
uv run ruff check .                                   # lint (line-length 100)
uv run datasage demo                                  # EXIT 0 gate before every commit
```

Signature tests worth reading first:
`test_validator_zero_false_rates_on_calibration` · `test_stream_is_not_trusted` ·
`test_fake_real_trusted_set_equivalence_on_gmv_code` · `test_naive_order_artifact_exists`.
CI runs the identical offline gate (ruff + pytest + demo EXIT 0) on every push to `main`.

Engineering conventions and architectural invariants live in [`AGENTS.md`](AGENTS.md);
the phase-by-phase build log lives in [`ROADMAP.md`](ROADMAP.md).

## Status

**v1.0** tagged (`a151d22`, 2026-08-26). Phases A–E complete: real kernel, Docker pool,
real-model closed loop, DuckDB pushdown, eval suite + reports. Phase F (multi-turn
follow-ups, MCP server, gVisor) is sketched in the roadmap.

## License

[MIT](LICENSE)
