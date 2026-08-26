"""DataSage CLI —— demo / validate / attribute。全程离线确定性。"""

from __future__ import annotations

import enum as _enum

import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="DataSage：沙箱数据分析 Agent（grounded answers MVP）")
console = Console()


@app.callback()
def _root() -> None:
    """DataSage 命令组。"""


@app.command()
def demo() -> None:
    """六幕演示：可信源 → 拦截篡改 → 派生链放行 → 校验器自检 → 归因对照 → 消融。"""
    from .answer import AnswerValidator
    from .calibration import evaluate_validator
    from .harness import TASKS, evaluate, run_episode
    from .kernel_capture import Session

    console.rule("[bold]1. 内核捕获：iopub 四类消息 + 可信源绑定[/bold]")
    session = Session()
    msgs = session.run(
        "total_gmv = 1250000\n"
        "q1 = 300000\n"
        "q2 = 350000\n"
        "users = 8000\n"
        "per_user = total_gmv / users\n"
        'print("done")\n'
        "missing_var = q4 + 1\n"
    )
    for m in msgs:
        if m.type == "execute_result":
            console.print(f"  [green]execute_result[/green] {m.content['variable']}"
                          f" = {m.content['value']}")
        elif m.type == "stream":
            console.print(f"  [blue]stream[/blue] {m.content['text'].strip()!r}"
                          "  [dim]← 不入可信集[/dim]")
        else:
            console.print(f"  [red]{m.type}[/red] {m.content.get('evalue', '')}")
    trusted = session.trusted.values()
    console.print(f"可信集合: { {k: v for k, v in trusted.items()} }")
    assert "missing_var" not in trusted, "error 后的变量不得入可信集"

    console.rule("[bold]2. ★ 幻觉拦截：答案数字 ×1.07「美化」→ 拒答[/bold]")
    task = TASKS[0]
    good = run_episode(task, validator_on=True)
    console.print(f"[green]✓ grounded 答案通过:[/green] {good.answer}")
    tampered_text = "上季度总 GMV 为 1337500 元。"      # 1250000 × 1.07
    verdict = AnswerValidator().validate(tampered_text, trusted)
    status = "[red]拦截[/red]" if not verdict.ok else "[red]漏放[/red]"
    console.print(f"{status} 篡改答案「{tampered_text}」")
    console.print(f"  原因: {verdict.reasons} 未匹配数字={verdict.unmatched}")

    console.rule("[bold]3. 归一化与派生链：不误杀合法表述[/bold]")
    variants = [
        ("总 GMV 为 $1,250,000（USD）", "千分位+货币符号"),
        ("GMV 约 1250000.00 元", "尾零+中文单位"),
        ("上半年 Q1+Q2 合计 650000 元", "派生链 q1+q2（若在可信集内则直配）"),
    ]
    for text, note in variants:
        v = AnswerValidator().validate(text, trusted)
        mark = "[green]放行[/green]" if v.ok else "[yellow]拒绝[/yellow]"
        extra = f"；派生审计: {v.derivations}" if v.derivations else ""
        console.print(f"{mark} 「{text}」 [dim]({note}){extra}[/dim]")

    console.rule("[bold]4. 校验器自检：60 例标定集（误报率/漏报率）[/bold]")
    report = evaluate_validator()
    table = Table()
    for col in ("样例数", "应放行通过", "应拦截拦截", "误报率", "漏报率"):
        table.add_column(col)
    table.add_row(
        str(report["cases"]), str(report["true_pass"]), str(report["true_block"]),
        f"{report['false_positive_rate']:.0%}", f"{report['false_negative_rate']:.0%}",
    )
    console.print(table)
    for failure in report["failures"][:5]:
        console.print(f"  [red]{failure}[/red]")

    console.rule("[bold]5. 波动归因：LMDI/Shapley vs 朴素差分的顺序伪影[/bold]")
    from .attribution import lmdi_decompose, naive_sequential, shapley_contributions

    before = {"DAU": 80_000.0, "转化率": 0.030, "ARPU": 42.0}
    after = {"DAU": 92_000.0, "转化率": 0.027, "ARPU": 47.5}
    lmdi = lmdi_decompose(before, after)
    shp = shapley_contributions(before, after)
    naive_a = naive_sequential(before, after, order=["DAU", "转化率", "ARPU"])
    naive_b = naive_sequential(before, after, order=["ARPU", "转化率", "DAU"])
    t2 = Table()
    for col in ("方法", "DAU 贡献", "转化率贡献", "ARPU 贡献", "残差"):
        t2.add_column(col)
    t2.add_row("LMDI(指标空间)", *[f"{lmdi.contributions[k]:+,.0f}" for k in before],
               f"{lmdi.residual:.1e}")
    t2.add_row("Shapley(指标空间)", *[f"{shp.contributions[k]:+,.0f}" for k in before],
               f"{shp.residual:.1e}")
    t2.add_row("naive·顺序A", *[f"{naive_a.contributions[k]:+,.0f}" for k in before],
               f"{naive_a.residual:+.0f}")
    t2.add_row("naive·顺序B", *[f"{naive_b.contributions[k]:+,.0f}" for k in before],
               f"{naive_b.residual:+.0f}")
    console.print(t2)
    gap = abs(naive_a.contributions["DAU"] - naive_b.contributions["DAU"])
    console.print(
        f"顺序伪影: 同一份数据，naive 两顺序对 DAU 的归因相差 {gap:,.0f}；"
        f"LMDI/Shapley 结论唯一且残差为 0"
    )

    console.rule("[bold]6. harness 三件套 mini：校验器 on/off 消融[/bold]")
    off = evaluate(validator_on=False)
    on = evaluate(validator_on=True)
    t3 = Table()
    for col in ("配置", "exact match", "平均幻觉数值数", "平均轮次"):
        t3.add_column(col)
    t3.add_row("validator OFF", f"{off.exact_match_rate:.0%}",
               f"{off.avg_hallucinated_numbers:.2f}", f"{off.avg_rounds:.2f}")
    t3.add_row("validator ON", f"{on.exact_match_rate:.0%}",
               f"{on.avg_hallucinated_numbers:.2f}", f"{on.avg_rounds:.2f}")
    console.print(t3)
    console.print("\n[green]demo 完成（全程离线，EXIT 0 即通过）[/green]")


@app.command()
def profile(path: str, sample_rows: int = 3) -> None:
    """CSV 数据画像：schema/基数/缺失率/采样 head + 路由决策。"""
    from .profiler import profile_csv, route

    prof = profile_csv(path, sample_rows=sample_rows)
    console.print(prof.summary_for_prompt())
    decision = route(prof)
    color = "cyan" if decision.engine == "duckdb" else "green"
    console.print(f"[{color}]路由 → {decision.engine}[/{color}] ({decision.reason})")


@app.command()
def attribute() -> None:
    """波动归因三方法对照（合成数据）。"""
    from .attribution import lmdi_decompose, naive_sequential, shapley_contributions

    before = {"DAU": 80_000.0, "conv": 0.030, "arpu": 42.0}
    after = {"DAU": 92_000.0, "conv": 0.027, "arpu": 47.5}
    for name, res in [
        ("lmdi", lmdi_decompose(before, after)),
        ("shapley", shapley_contributions(before, after)),
        ("naive(A)", naive_sequential(before, after, ["DAU", "conv", "arpu"])),
        ("naive(B)", naive_sequential(before, after, ["arpu", "conv", "DAU"])),
    ]:
        console.print(f"{name:10s} contrib={res.contributions} residual={res.residual:.2e}")


class Backend(str, _enum.Enum):
    """真模型端点选择：两者都是免费档（AGENTS.md 免费红线）。"""

    nemotron = "nemotron"
    zen = "zen"


@app.command()
def ask(question: str = typer.Argument("总 GMV 是多少？"),
        offline: bool = typer.Option(True, help="True=ScriptedLLM 离线确定性演示；"
                                              "False=真模型"),
        backend: Backend = typer.Option(Backend.nemotron, "-b", "--backend",
                                        help="真模型免费端点：nemotron（需 "
                                             "NVIDIA_API_KEY）或 zen 免费档"
                                             "（需 OPENCODE_API_KEY）"),
        model: str = typer.Option("", help="模型 ID；zen 仅接受免费白名单"
                                        "（llm.ZEN_FREE_MODELS），付费 ID 构造期拒绝"),
        max_combo: int = typer.Option(3, help="校验器派生闭包宽度上限"
                                           "（§9.2-2；收紧后多值派生会被拒答）")) -> None:
    """Grounded Agent 端到端：问题 → 受限代码 → 内核执行 → 校验守门答案。"""
    from .agent import GroundedAgent
    from .llm import NemotronClient, ScriptedLLM, ZenClient
    from .profiler import profile_records

    rows_ns = {
        "rows": [
            {"city": "上海", "gmv": 299.5},
            {"city": "北京", "gmv": 159.0},
            {"city": "上海", "gmv": 1200.0},
        ]
    }
    # 画像摘要走 profiler 自动管线（§9.2-12）：不再手写，防随数据演化漂移
    profile = profile_records("orders.csv", rows_ns["rows"]).summary_for_prompt()
    code = "total = sum(r['gmv'] for r in rows)\n"
    good_answer = "总 GMV 为 1658.5 元。"

    if offline:
        # 拒答→重试→放行的确定性记录（×1.07 美化第一次被拦，反馈原因后重试）
        llm = ScriptedLLM([
            f"```python\n{code}```",
            "总 GMV 为 1774.6 元。",          # 1658.5 × 1.07 —— 幻觉注入
            good_answer,
        ])
    else:
        client_cls = NemotronClient if backend is Backend.nemotron else ZenClient
        if not client_cls.available():
            console.print(f"[red]缺少环境变量 {client_cls.API_KEY_ENV}"
                          "[/red]（免费档端点，禁止付费 API）")
            raise typer.Exit(2)
        try:
            llm = client_cls(model=model) if model else client_cls()
        except RuntimeError as exc:              # zen 免费白名单构造期拒绝等
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(2) from exc

    agent = GroundedAgent(llm, profile_summary=profile, max_combo=max_combo)
    res = agent.ask(question, bootstrap_namespace=rows_ns)
    console.rule("[bold]Grounded Agent 执行记录[/bold]")
    console.print(f"问题: {question}")
    console.print(f"[cyan]生成代码[/cyan]（受限子集静态门禁通过）:\n{res.code}")
    for rej in res.rejections:
        console.print(f"  [red]拒答[/red] {rej}")
    console.print(f"轮次: answer={res.rounds}, planner={res.planner_attempts}")
    console.print(f"可信集: {res.trusted_values}")
    mark = "[green]✓ grounded[/green]" if res.ok else "[red]✗ 未通过校验[/red]"
    console.print(f"{mark} 最终答案: {res.answer or '(空)'}")
    if not res.ok:
        raise typer.Exit(1)


@app.command("dabstep-fetch")
def dabstep_fetch() -> None:
    """下载 DABstep 数据集（adyen/DABstep，CC-BY-4.0，约 24MB，走 hf-mirror）。"""
    from .dabstep import fetch_data

    fetch_data()


@app.command("dabstep-report")
def dabstep_report(
    split: str = typer.Option("dev", help="dev（带 gold 本地评分）或 all（仅出答案文件）"),
    out_dir: str = typer.Option("runs/dabstep"),
) -> None:
    """规则基线跑 DABstep：真实数据 exact-match + 幻觉数值率 + 报告落盘。"""
    from pathlib import Path as _Path

    from .dabstep import render_report, run_eval, write_submission

    out = _Path(out_dir)
    results = run_eval(split)
    report = render_report(results)
    (out / "report.md").parent.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report, encoding="utf-8")
    submission = write_submission(results, out / f"submission_{split}.jsonl")

    table = Table(title=f"DABstep {split} · 规则基线")
    for col in ("task", "level", "answered", "correct", "halluc"):
        table.add_column(col)
    for r in results:
        table.add_row(r.task_id, r.level, str(r.answered),
                      "✓" if r.correct else "—", str(r.hallucinated_numbers))
    console.print(table)
    answered = [r for r in results if r.answered]
    em_all = sum(r.correct for r in results) / len(results) if results else 0.0
    em_ans = sum(r.correct for r in answered) / len(answered) if answered else 0.0
    console.print(
        f"EM(全量)={em_all:.0%} · EM(已答)={em_ans:.0%} · "
        f"幻觉数值={sum(r.hallucinated_numbers for r in results)} 个"
    )
    console.print(f"报告: {out / 'report.md'}\n提交文件: {submission}")


if __name__ == "__main__":
    app()
