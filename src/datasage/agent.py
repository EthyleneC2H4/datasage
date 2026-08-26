"""Grounded Agent（Phase C）：自然语言问题 → 受限代码 → 内核执行 → 校验器守门的 grounded 答案。

流水线与门禁次序（不可调换）：
1. **planner**：LLM 依据画像摘要 + 问题产出受限子集分析代码；
2. **静态门禁**：`restricted.validate_code` 白名单检查——违规代码永不入内核
   （不可信代码不执行，直接带违规原因重试）；
3. **内核执行**：Session.run（fake 默认 / real 需 extra）；error 消息断 cell，
   错误原因回传重试；
4. **answer**：LLM 依据「变量名 = 可信值」清单 + 问题渲染自然语言答案，
   system 指令要求只准引用给定变量；
5. **AnswerValidator 硬门禁**：答案每个数字必须 ∈ 可信集/派生闭包；拒答时把
   未匹配数字与原因回传模型重试（retry 带反馈，不是盲目重跑）。

消融口径（harness 的 ON/OFF 在真 LLM 上的对应物）：OFF 臂 = 无第 5 步
（祈祷组：仅靠 system 提示词约束）；ON 臂 = 全流程。ScriptedLLM 使两条臂的
离线复现确定性成立。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .answer import AnswerValidator
from .kernel_capture import Session
from .llm import ChatMessage, LLMBackend
from .restricted import ALLOWED_CALLS, validate_code

_FENCED_RE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.DOTALL)

PLANNER_SYSTEM = f"""你是数据分析代码规划器。只允许输出一段受限 Python 代码（用 ```python 围栏）。
受限子集语法：
- 仅允许赋值语句 `name = 表达式` 与表达式语句；
- 表达式允许四则运算、比较、and/or、下标、生成器/列表推导；
- 仅允许调用这些内建：{", ".join(sorted(ALLOWED_CALLS))}；
- 禁止 import、属性访问（x.y）、方法调用、lambda、f-string、while/for 语句；
- 数据已预置在命名空间（如 rows: list[dict]，键为列名）。
输出代码必须把最终结论赋值给变量。禁止输出解释性文字。"""

ANSWER_SYSTEM = """你是数据分析答案撰写者。规则：
1. 只能引用【可信变量清单】中给出的变量值，禁止引入任何其他数字；
2. 数字必须原样使用给定精度，禁止凑整、美化、估算；
3. 用一句中文自然语言作答。"""


def extract_fenced_code(text: str) -> str:
    m = _FENCED_RE.search(text)
    return m.group(1).strip() if m else text.strip()


@dataclass
class AgentResult:
    question: str
    answer: str
    ok: bool                       # 最终答案过校验器
    rounds: int = 1                # answer 轮数（含拒答重试）
    planner_attempts: int = 1      # 规划轮数（含静态门禁/内核错误重试）
    rejections: list[str] = field(default_factory=list)
    trusted_values: dict[str, float] = field(default_factory=dict)
    code: str = ""


class GroundedAgent:
    def __init__(self, llm: LLMBackend, *, profile_summary: str = "",
                 max_planner_retries: int = 2,
                 max_answer_retries: int = 2,
                 validator: AnswerValidator | None = None,
                 validator_on: bool = True,
                 session: Session | None = None,
                 max_combo: int = 3) -> None:
        """session 注入口（§9.2-1）：缺省每次 ask 新建 fake Session（离线确定性
        不变）；注入 Session(provider="real") 即切真内核端到端。注入的会话跨
        ask 复用且可信集累积——这是多轮增量分析的刻意语义（Phase F 预研），
        校验器看到的是同一会话内全部内核产物；需要隔离就每次新建传入。
        max_combo（§9.2-2）：派生闭包宽度上限，仅在未显式注入 validator 时生效；
        收紧是显式配置——两值派生在 max_combo=1 下会被拒答。"""
        self.llm = llm
        self.profile_summary = profile_summary
        self.max_planner_retries = max_planner_retries
        self.max_answer_retries = max_answer_retries
        self.validator = validator if validator is not None \
            else AnswerValidator(max_combo=max_combo)
        self.validator_on = validator_on
        self.session = session

    def _plan(self, question: str, session: Session) -> tuple[str, int]:
        """规划循环：静态门禁 → 执行 → 错误反馈重试。返回 (code, attempts)。

        session 已由 ask() 完成装配（seed_namespace：可信输入数据，非 LLM 代码）。
        """
        messages: list[ChatMessage] = [
            ChatMessage("system", PLANNER_SYSTEM),
            ChatMessage("user",
                        f"数据画像:\n{self.profile_summary}\n\n问题: {question}"),
        ]
        for attempt in range(1, self.max_planner_retries + 1):
            resp = self.llm.chat(messages)
            code = extract_fenced_code(resp)
            violations = validate_code(code)
            if violations:
                messages.append(ChatMessage("assistant", resp))
                messages.append(ChatMessage(
                    "user", "代码被静态门禁拒绝，未执行。违规:\n- "
                    + "\n- ".join(violations) + "\n请修正后重新输出完整代码。"))
                continue
            msgs = session.run(code)
            errors = [m for m in msgs if m.type == "error"]
            if errors:
                e = errors[0].content
                messages.append(ChatMessage("assistant", resp))
                messages.append(ChatMessage(
                    "user", f"内核执行失败: {e.get('ename')}: {e.get('evalue')}"
                    "（error 断 cell，后续语句未执行）。请修正后重新输出完整代码。"))
                continue
            return code, attempt
        raise RuntimeError("planner 重试耗尽：生成的代码始终无法通过门禁或执行")

    def ask(self, question: str, bootstrap_namespace: dict | None = None) -> AgentResult:
        """bootstrap_namespace 经 Session.seed_namespace 装配：键须为合法标识符、
        值须可字面量表示（seed_namespace 前置校验强制），且永不入可信集。"""
        session = self.session if self.session is not None else Session()
        if bootstrap_namespace:
            session.seed_namespace(bootstrap_namespace)
        code, planner_attempts = self._plan(question, session)
        trusted = session.trusted.values()

        listing = "\n".join(f"- {k} = {v!r}" for k, v in sorted(trusted.items()))
        messages: list[ChatMessage] = [
            ChatMessage("system", ANSWER_SYSTEM),
            ChatMessage("user",
                        f"可信变量清单:\n{listing}\n\n问题: {question}\n"
                        f"分析代码产出的变量如上，请作答。"),
        ]
        rounds, rejections = 0, []
        while rounds <= self.max_answer_retries:
            rounds += 1
            answer = self.llm.chat(messages).strip()
            if not self.validator_on:
                return AgentResult(question, answer, ok=True, rounds=rounds,
                                   planner_attempts=planner_attempts,
                                   rejections=rejections,
                                   trusted_values=trusted, code=code)
            verdict = self.validator.validate(answer, trusted)
            if verdict.ok:
                return AgentResult(question, answer, ok=True, rounds=rounds,
                                   planner_attempts=planner_attempts,
                                   rejections=rejections,
                                   trusted_values=trusted, code=code)
            rejections.append(
                f"round{rounds}: {verdict.reasons[0]} 未匹配={verdict.unmatched}")
            if rounds > self.max_answer_retries:
                break
            messages.append(ChatMessage("assistant", answer))
            messages.append(ChatMessage(
                "user",
                "答案被幻觉数值校验器拒答：以下数字不在可信集合及其派生闭包内: "
                f"{verdict.unmatched}。只能引用可信变量清单中的数值"
                "（或其算术组合），请重新作答。"))
        return AgentResult(question, "", ok=False, rounds=rounds,
                           planner_attempts=planner_attempts,
                           rejections=rejections, trusted_values=trusted, code=code)
