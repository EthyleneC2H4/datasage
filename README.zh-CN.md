<div align="center">

# DataSage

**把分析答案中的数字追溯到计算结果。** 从一个可复现的例子出发，查看程序算出了什么，以及校验器为何接受或拒绝答案。

[离线演示](#离线演示) · [评测报告](docs/eval_report.md) · [使用指南](docs/guide.zh-CN.md) · [English](README.md) · [![CI](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/EthyleneC2H4/datasage/actions/workflows/ci.yml)

</div>

## 离线演示

使用 Python 3.11+ 和 uv。下面的脚本示例无需模型密钥。

```bash
git clone https://github.com/EthyleneC2H4/datasage.git
cd datasage
uv sync --frozen
uv run datasage ask "总 GMV 是多少？" --offline
```

首轮答案刻意引入了一个不受计算结果支持的数字。

| 步骤 | 观察结果 |
| --- | --- |
| 计算 | 内核返回 `total = 1658.5`。 |
| 校验 | 首轮答案引用了 `1774.6`，被校验器拒绝。 |
| 重试 | 第二轮使用 `1658.5`，通过校验。 |

## 数字有出处，答案就一定正确吗？

即使全年合计算得完全正确，用它回答月度问题依然会错。在[真实模型的 31 题对照](docs/eval_report.md)中，开启校验后，无依据的数字由 1 个降为 0 个。完全匹配的答案从 30 个降至 29 个，开启校验的一组有 1 次任务失败。

[![关闭校验时答对 30 题，出现 1 个无依据的数字。开启时答对 29 题，无依据的数字降至 0 个。](docs/assets/validation-results.svg)](docs/eval_report.md)

离线演示说明程序如何处理已知错误。真实模型实验记录特定样本中出现这类问题的频率，两者需要分开解读。

## 沿着数字读源码

[受限执行](src/datasage/restricted.py) → [内核输出](src/datasage/kernel_capture.py) → [答案校验](src/datasage/answer.py)

运行 `uv run datasage demo` 查看校准和归因示例。[执行指南](docs/guide.zh-CN.md)介绍真实内核与 Docker 选项，[DuckDB 基准](docs/benchmark_duckdb.md)说明如何选择执行引擎，[路线图](ROADMAP.md)列出实现边界。

[测试目录](tests/) · [MIT 许可证](LICENSE)
