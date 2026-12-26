<div align="center">

# DataSage

**Trace each number in a data analysis answer back to a computation.** Run a query, inspect what the kernel returned and see why an answer was accepted or rejected.

[Offline demo](#offline-demo) · [Evaluation](docs/eval_report.md) · [Guide](docs/guide.md) · [简体中文](README.zh-CN.md) · [![CI](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml)

</div>

## Offline demo

Use Python 3.11+ and uv. The scripted example works without a model key.

```bash
git clone https://github.com/EthyleneC2H4/datasage.git
cd datasage
uv sync --frozen
uv run datasage ask "What was total GMV?" --offline
```

The example deliberately introduces a wrong number on the first attempt.

| Step | What happens |
| --- | --- |
| Compute | The kernel returns `total = 1658.5`. |
| Check | The draft answer cites `1774.6`. The validator rejects that number. |
| Retry | The second answer uses `1658.5` and passes. |

## Does provenance guarantee accuracy?

A yearly total can come from a valid calculation and still answer a monthly question incorrectly. In the [31-question live-model experiment](docs/eval_report.md), validation removed one unsupported number. Exact matches fell from 30 to 29, and one episode failed with validation enabled.

[![Validator off, 30 of 31 exact answers and 1 unsupported number. Validator on, 29 of 31 exact answers and 0 unsupported numbers.](docs/assets/validation-results.svg)](docs/eval_report.md)

The live comparison and the scripted demo measure different behaviors. The demo shows a known failure. The live run measures how often one occurred in a particular sample.

## Follow the evidence

[Restricted execution](src/datasage/restricted.py) → [Kernel outputs](src/datasage/kernel_capture.py) → [Answer validation](src/datasage/answer.py)

Run `uv run datasage demo` to explore calibration and attribution. See the [execution guide](docs/guide.md) for real-kernel and Docker options, the [DuckDB benchmark](docs/benchmark_duckdb.md) for engine selection, and the [roadmap](ROADMAP.md) for current limits.

[Tests](tests/) · [MIT license](LICENSE)
