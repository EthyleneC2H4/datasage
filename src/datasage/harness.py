"""评测 harness：exact-match + 幻觉数值率 + 校验器 on/off 消融（提案 §5 三件套 mini）。

MockAnalysisAgent 是脚本化 agent：执行任务给定的分析代码 → 用答案模板渲染结论。
- validator ON：渲染值只能取自可信集（幻觉注入被拒答并触发一次重试）；
- validator OFF：模拟无护栏 agent——模板里混入 ×1.07 的「美化」数字直接出答案。
全程免 LLM-judge：exact-match 归一化比对。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .answer import AnswerValidator, extract_numbers
from .kernel_capture import Session

EPS = 1e-6


@dataclass
class Task:
    qid: str
    question: str
    code: str                 # 分析代码（FakeKernel 执行，产出可信集）
    answer_template: str      # 含 {var} 引用的答案模板
    gold: float               # golden 由 SQL/内核计算而非人工拍定


@dataclass
class EpisodeResult:
    """单题 episode 记录——字段口径与 agent.AgentResult 统一（§9.2-13）：
    ok / answer / rounds / rejections 列表。correct/final_answer/rejected_once
    旧名退役；hallucinated_numbers 是评测侧指标，agent 臂由校验器对最终答案
    计数补齐，两臂因此可同表聚合出报告。
    """

    qid: str
    ok: bool
    hallucinated_numbers: int
    rounds: int = 1
    rejections: list[str] = field(default_factory=list)
    answer: str = ""
    code: str = ""                  # agent 产出代码（scripted 臂为空；对齐 AgentResult）


TASKS = [
    Task(
        qid="gmv-total",
        question="上季度总 GMV 是多少？",
        code="total_gmv = 1250000\n",
        answer_template="上季度总 GMV 为 {total_gmv} 元。",
        gold=1_250_000.0,
    ),
    Task(
        qid="half-year",
        question="上半年合计 GMV？",
        code="q1 = 300000\nq2 = 350000\nh1 = q1 + q2\n",
        answer_template="上半年合计 GMV 为 {h1} 元。",
        gold=650_000.0,
    ),
    Task(
        qid="per-user",
        question="人均 GMV（元/人，保留两位小数）？",
        code="total_gmv = 1250000\nusers = 8000\nper_user = total_gmv / users\n",
        answer_template="人均 GMV 约 {per_user:.2f} 元。",
        gold=156.25,
    ),
]


def exact_match(answer_text: str, gold: float, eps: float = EPS) -> bool:
    """DABstep 协议 mini 版：归一化后精确比对（免 LLM-judge）。

    与校验器同口径：答案自身显示精度的舍入容差内视为命中
    （模板 :.1%/:.2f 的诚实舍入不应判错题）。
    """
    from .answer import candidate_values, rounding_slack

    return any(
        any(abs(c - gold) <= eps * max(1.0, abs(gold)) + rounding_slack(tok)
            for c in candidate_values(tok))
        for tok in extract_numbers(answer_text)
    )


def _render(task: Task, session: Session) -> str:
    """模板只允许引用变量——变量必须来自会话命名空间（架构约束）。

    直接传原始浮点值：格式化交给模板自身的 format spec，
    避免先渲染成字符串再被 `:.2f` 二次格式化炸掉。
    """
    return task.answer_template.format(**session.kernel.namespace)


def run_episode(task: Task, validator_on: bool) -> EpisodeResult:
    session = Session()
    session.run(task.code)                      # 真实执行 → 可信集就绪
    validator = AnswerValidator()

    answer = _render(task, session)
    rejections: list[str] = []
    rounds = 1
    if validator_on:
        verdict = validator.validate(answer, session.trusted.values())
        if not verdict.ok:
            # 拒答 → 重试：直接传原始浮点值重渲染（消除格式歧义来源）再校验
            rejections.append(
                f"round{rounds}: {verdict.reasons[0]} 未匹配={verdict.unmatched}")
            rounds = 2
            answer = task.answer_template.format(**dict(session.kernel.namespace))
            verdict2 = validator.validate(answer, session.trusted.values())
            if not verdict2.ok:
                return EpisodeResult(task.qid, False,
                                     len(verdict2.unmatched), rounds,
                                     rejections, answer)
    else:
        # 无护栏臂：模拟「美化」幻觉——把全部数字替换为 ×1.07 版本直接出答案
        hallucinated = {k: v * 1.07 for k, v in session.kernel.namespace.items()}
        answer = task.answer_template.format(**hallucinated)

    hall = sum(
        1
        for tok in extract_numbers(answer)
        if not AnswerValidator().validate(tok, session.trusted.values()).ok
    )
    return EpisodeResult(task.qid, exact_match(answer, task.gold), hall,
                         rounds, rejections, answer)


def agent_episode(task: Task, validator_on: bool = True) -> EpisodeResult:
    """agent 臂 episode（§9.2-13 解锁）：ScriptedLLM 驱动真 GroundedAgent 走
    完整流水线（planner 静态门禁 → 内核执行 → answer → 校验器硬门禁），把
    AgentResult 折算成统一口径的 EpisodeResult。OFF 臂脚本化 ×1.07 美化答案，
    与 scripted 臂消融语义一致；全程离线确定性。"""
    from .agent import GroundedAgent
    from .llm import ScriptedLLM

    probe = Session()
    probe.run(task.code)                        # 预演拿命名空间供脚本化作答
    ns = probe.kernel.namespace
    if validator_on:
        scripted_answer = task.answer_template.format(**ns)
    else:
        scripted_answer = task.answer_template.format(
            **{k: v * 1.07 for k, v in ns.items()})
    agent = GroundedAgent(
        ScriptedLLM([f"```python\n{task.code}```", scripted_answer]),
        validator_on=validator_on,
    )
    res = agent.ask(task.question)
    hall = sum(
        1
        for tok in extract_numbers(res.answer)
        if not AnswerValidator().validate(tok, res.trusted_values).ok
    )
    return EpisodeResult(qid=task.qid,
                         ok=res.ok and exact_match(res.answer, task.gold),
                         hallucinated_numbers=hall,
                         rounds=res.rounds,
                         rejections=list(res.rejections),
                         answer=res.answer, code=res.code)


@dataclass
class SuiteReport:
    n: int
    exact_match_rate: float
    avg_hallucinated_numbers: float
    avg_rounds: float
    episodes: list[EpisodeResult] = field(default_factory=list)


def aggregate_episodes(episodes: list[EpisodeResult]) -> SuiteReport:
    """统一口径的聚合入口：scripted 臂与 agent 臂（或任意混合）同表出报告。"""
    n = len(episodes)
    if n == 0:
        return SuiteReport(n=0, exact_match_rate=0.0,
                           avg_hallucinated_numbers=0.0, avg_rounds=0.0)
    return SuiteReport(
        n=n,
        exact_match_rate=sum(e.ok for e in episodes) / n,
        avg_hallucinated_numbers=(sum(e.hallucinated_numbers for e in episodes) / n),
        avg_rounds=sum(e.rounds for e in episodes) / n,
        episodes=list(episodes),
    )


# ---- §9.1-1 真模型消融臂 ------------------------------------------------------
# 语义注记（诚实口径）：probe 出的任务命名空间整体作 bootstrap 种子（含中间量
# 与结论变量），与生产 ask 流程的装配语义一致；因此真模型臂考核的是「答案是否
# 走可信链 + 校验器能否拦截幻觉/放行诚实表述」，不是规划智力（后者由 DABstep
# 真实数据臂承担）。种子经 seed_namespace 前置校验，永不入可信集——结论必须
# 经本轮内核 execute_result 才可被答案引用。

def real_llm_episode(task: Task, llm, validator_on: bool = True) -> EpisodeResult:
    """真模型臂单题 episode：planner 与 answer 都由传入 backend 驱动，
    走完整 GroundedAgent 流水线（静态门禁→内核→校验器→拒答重试）。"""
    from .agent import GroundedAgent

    probe = Session()
    probe.run(task.code)                        # 预演拿任务命名空间作种子
    seeds = dict(probe.kernel.namespace)
    profile = "可用变量与取值:\n" + "\n".join(
        f"- {k} = {v!r}" for k, v in sorted(seeds.items()))
    agent = GroundedAgent(llm, profile_summary=profile, validator_on=validator_on)
    res = agent.ask(task.question, bootstrap_namespace=seeds)
    hall = sum(
        1
        for tok in extract_numbers(res.answer)
        if not AnswerValidator().validate(tok, res.trusted_values).ok
    )
    return EpisodeResult(qid=task.qid,
                         ok=res.ok and exact_match(res.answer, task.gold),
                         hallucinated_numbers=hall,
                         rounds=res.rounds,
                         rejections=list(res.rejections),
                         answer=res.answer, code=res.code)


def run_real_ablation(tasks: list[Task], llm_factory, out_dir) \
        -> dict[str, SuiteReport]:
    """OFF/ON 双臂跑批（§9.1-1）。llm_factory(validator_on) -> LLMBackend；
    逐题 JSONL 落盘 out_dir/transcripts_{arm}.jsonl（增量写，限流中断不丢已
    完成题），记录供 §9.1-2 标定集采真语料。"""
    import json as _json
    from pathlib import Path as _Path

    out = _Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    reports: dict[str, SuiteReport] = {}
    for arm, validator_on in (("on", True), ("off", False)):
        llm = llm_factory(validator_on)
        model_name = getattr(llm, "model", "scripted")
        path = out / f"transcripts_{arm}.jsonl"
        episodes: list[EpisodeResult] = []
        with path.open("w", encoding="utf-8") as fh:
            for task in tasks:
                error: str | None = None
                try:
                    ep = real_llm_episode(task, llm, validator_on=validator_on)
                except Exception as exc:    # 限流耗尽等：单题失败不炸整批
                    error = f"{type(exc).__name__}: {exc}"
                    ep = EpisodeResult(task.qid, False, 0, 0,
                                       [f"episode 异常: {error}"], "")
                episodes.append(ep)
                fh.write(_json.dumps({
                    "qid": task.qid, "arm": arm, "model": model_name,
                    "question": task.question, "answer": ep.answer,
                    "code": ep.code,
                    # ok_agent=agent 层放行（返回了最终答案）；correct=exact-match，
                    # 两者分离：OFF 臂 ok_agent 恒真但 correct 才是质量
                    "ok_agent": bool(ep.answer.strip()),
                    "correct": exact_match(ep.answer, task.gold),
                    "hallucinated_numbers": ep.hallucinated_numbers,
                    "rounds": ep.rounds, "rejections": list(ep.rejections),
                    "error": error,
                }, ensure_ascii=False) + "\n")
                fh.flush()
        reports[arm] = aggregate_episodes(episodes)
    return reports


def evaluate(validator_on: bool, tasks: list[Task] | None = None) -> SuiteReport:
    return aggregate_episodes(
        [run_episode(t, validator_on) for t in (tasks or TASKS)])
