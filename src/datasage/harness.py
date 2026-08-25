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
    qid: str
    correct: bool
    hallucinated_numbers: int
    rejected_once: bool = False
    rounds: int = 1
    final_answer: str = ""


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
    rejected = False
    rounds = 1
    if validator_on:
        verdict = validator.validate(answer, session.trusted.values())
        if not verdict.ok:
            # 拒答 → 重试：直接传原始浮点值重渲染（消除格式歧义来源）再校验
            rejected = True
            rounds = 2
            answer = task.answer_template.format(**dict(session.kernel.namespace))
            verdict2 = validator.validate(answer, session.trusted.values())
            if not verdict2.ok:
                return EpisodeResult(task.qid, False,
                                     len(verdict2.unmatched), rejected, rounds, answer)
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
                         rejected, rounds, answer)


@dataclass
class SuiteReport:
    n: int
    exact_match_rate: float
    avg_hallucinated_numbers: float
    avg_rounds: float
    episodes: list[EpisodeResult] = field(default_factory=list)


def evaluate(validator_on: bool, tasks: list[Task] | None = None) -> SuiteReport:
    eps_results = [run_episode(t, validator_on) for t in (tasks or TASKS)]
    n = len(eps_results)
    return SuiteReport(
        n=n,
        exact_match_rate=sum(e.correct for e in eps_results) / n,
        avg_hallucinated_numbers=sum(e.hallucinated_numbers for e in eps_results) / n,
        avg_rounds=sum(e.rounds for e in eps_results) / n,
        episodes=eps_results,
    )
