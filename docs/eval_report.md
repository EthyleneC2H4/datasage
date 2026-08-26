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
