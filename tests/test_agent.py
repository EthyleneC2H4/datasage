"""Phase C 离线确定性测试：受限 DSL 门禁 + GroundedAgent 拒答→重试闭环。

全程 ScriptedLLM（无网络/无随机），覆盖 roadmap DoD：
- 不可信代码永不直接入内核（静态门禁拒绝 + 攻击面样本）；
- answer 必须过 AnswerValidator；拒答→重试循环真实发生且带失败原因反馈；
- validator OFF 臂（祈祷组）与 ON 臂（架构组）行为分叉可复现。
"""

from __future__ import annotations

import pytest

from datasage.agent import GroundedAgent, extract_fenced_code
from datasage.llm import ScriptedLLM
from datasage.restricted import validate_code, validate_expression

ROWS = [
    {"city": "上海", "gmv": 299.5},
    {"city": "北京", "gmv": 159.0},
    {"city": "上海", "gmv": 1200.0},
]

GOOD_CODE = "total = sum(r['gmv'] for r in rows)\n"
GOOD_ANSWER = "总 GMV 为 1658.5 元。"
HALLUCINATED_ANSWER = "总 GMV 为 1774.6 元。"          # ×1.07 美化


def _agent(responses: list[str], **kw) -> GroundedAgent:
    return GroundedAgent(ScriptedLLM(responses), **kw)


# ---- 受限 DSL 门禁 -----------------------------------------------------------


def test_gate_allows_aggregate_subset():
    assert validate_code("total = sum(r['gmv'] for r in rows if r['city'] == '上海')") == []
    assert validate_code("avg = total / len(rows)") == []
    assert validate_code("x = round(total * 1.0, 2)") == []
    assert validate_code("x = [r['gmv'] for r in rows]") == []


@pytest.mark.parametrize("code,why", [
    ("import os", "语句类型"),
    ("from os import path", "语句类型"),
    ("x = __import__('os').getcwd()", "属性访问"),
    ("x = open('/etc/passwd')", "不允许调用: open"),
    ("x = (lambda: 1)()", "lambda"),
    ("x = 'a'.upper()", "禁止属性访问"),
    ("while True:\n    pass", "语句类型"),
    ("x = f'{rows}'", "f-string"),
    ("x = eval('1+1')", "不允许调用: eval"),
])
def test_gate_rejects_attacks(code, why):
    violations = validate_code(code)
    assert violations
    assert any(why in v for v in violations)


def test_gate_rejects_dunder_chain_escape():
    assert validate_expression("().__class__") != []
    assert validate_code("d = {}\nx = d.__class__") != []


def test_fakekernel_enforces_same_whitelist():
    """替身内核强制执行同一份白名单：违规表达式 → error 消息断 cell。"""
    from datasage.kernel_capture import Session

    s = Session()
    msgs = s.run("__evil = __import__('os')\n")
    assert any(m.type == "error" and "不允许调用" in m.content["evalue"] for m in msgs)
    assert "__evil" not in s.trusted


# ---- agent 闭环 --------------------------------------------------------------


def test_happy_path_grounded_answer():
    agent = _agent([f"```python\n{GOOD_CODE}```", GOOD_ANSWER])
    res = agent.ask("总 GMV 是多少？", bootstrap_namespace={"rows": ROWS})
    assert res.ok and res.rounds == 1 and res.planner_attempts == 1
    assert res.trusted_values == {"total": 1658.5}
    assert not res.rejections


def test_hallucinated_answer_rejected_then_retry_with_feedback():
    """拒答→重试真实发生；第二次才放行（rounds=2，rejections 有记录）。"""
    agent = _agent([f"```python\n{GOOD_CODE}```",
                    HALLUCINATED_ANSWER,
                    GOOD_ANSWER])
    res = agent.ask("总 GMV 是多少？", bootstrap_namespace={"rows": ROWS})
    assert res.ok and res.rounds == 2
    assert len(res.rejections) == 1 and "1774.6" in res.rejections[0]
    # 反馈确实回传给模型：第三次调用（answer retry）的 user 消息含拒答原因
    third_call = agent.llm.calls[2]
    assert any("1774.6" in m.content for m in third_call if m.role == "user")


def test_planner_violation_feedback_retry():
    bad_code = "import os\ntotal = sum(r['gmv'] for r in rows)\n"
    agent = _agent([f"```python\n{bad_code}```",
                    f"```python\n{GOOD_CODE}```",
                    GOOD_ANSWER])
    res = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert res.planner_attempts == 2
    feedback = agent.llm.calls[1][-1].content
    assert "静态门禁" in feedback


def test_kernel_error_feedback_retry():
    undefined_code = "total = missing_var + 1\n"
    agent = _agent([f"```python\n{undefined_code}```",
                    f"```python\n{GOOD_CODE}```",
                    GOOD_ANSWER])
    res = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert res.planner_attempts == 2 and res.ok
    feedback = agent.llm.calls[1][-1].content
    assert "NameError" in feedback


def test_permanent_hallucination_fails_honestly():
    agent = _agent([f"```python\n{GOOD_CODE}```",
                    HALLUCINATED_ANSWER,
                    HALLUCINATED_ANSWER,
                    HALLUCINATED_ANSWER])
    res = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert not res.ok and res.answer == "" and len(res.rejections) == 3


def test_validator_off_arm_passes_hallucination_through():
    """OFF 臂（祈祷组）：同样的美化数字直接出答案——消融对照的 OFF 侧。"""
    agent = _agent([f"```python\n{GOOD_CODE}```", HALLUCINATED_ANSWER],
                   validator_on=False)
    res = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert res.ok and "1774.6" in res.answer   # 无护栏 → 幻觉数字畅通


def test_extract_fenced_code_variants():
    assert extract_fenced_code("```python\nx = 1\n```") == "x = 1"
    assert extract_fenced_code("```\nx = 1\n```") == "x = 1"
    assert extract_fenced_code("x = 1") == "x = 1"


# ---- session 注入与装配语义（§9.2-1：agent × real_kernel 打通的离线半边）-------


def test_seed_namespace_keeps_seeds_out_of_trusted():
    """装配语义：seed 入命名空间供分析代码引用，但不入可信集——float seed 同样不入
    （可信集只认会话执行产生的 execute_result，fake 与 real 双轨口径一致）。"""
    from datasage.kernel_capture import Session

    s = Session()
    s.seed_namespace({"rows": ROWS, "tax_rate": 0.13})
    assert s.kernel.namespace["rows"] == ROWS
    assert s.kernel.namespace["tax_rate"] == 0.13
    assert s.trusted.values() == {}
    msgs = s.run(GOOD_CODE)
    assert s.trusted.values() == {"total": 1658.5}
    assert [m.type for m in msgs] == ["execute_result"]


def test_seed_rejects_non_literal_values_before_execution():
    """装配可信边界（评审 finding）：seed 值必须可 repr 字面量往返表示——
    恶意 __repr__ 渲染成任意 Python 的情况在进内核前被拒，fake/real 同口径，
    拒绝发生在任何执行之前（命名空间零污染）。"""
    from datasage.kernel_capture import Session

    class Evil:
        def __repr__(self) -> str:
            return "__import__('os').system('id')"

    s = Session()
    with pytest.raises(RuntimeError, match="装配"):
        s.seed_namespace({"rows": ROWS, "evil": Evil()})
    assert s.kernel.namespace == {}


def test_seed_rejects_non_identifier_keys():
    """键轴同理：非标识符键会在 real 上插值成可执行 Python 行——前置校验直接拒绝。"""
    from datasage.kernel_capture import Session

    s = Session()
    with pytest.raises(RuntimeError, match="装配"):
        s.seed_namespace({"rows\nos.system('id')": 1})
    assert s.kernel.namespace == {}


def test_agent_uses_injected_session():
    """注入的 session 被实际使用（执行发生在其上），而非每次 ask 新建。"""
    from datasage.kernel_capture import Session

    session = Session()
    agent = _agent([f"```python\n{GOOD_CODE}```", GOOD_ANSWER], session=session)
    res = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert res.ok
    assert session.trusted.values() == {"total": 1658.5}


def test_injected_session_accumulates_across_asks():
    """注入会话 = 多轮增量分析语义：可信集跨 ask 累积是刻意行为（Phase F 预研），
    校验器看到的是同一会话内全部内核产物；默认无注入则每次新建、天然隔离。"""
    from datasage.kernel_capture import Session

    session = Session()
    agent = _agent([f"```python\n{GOOD_CODE}```", GOOD_ANSWER,
                    "```python\navg = total / len(rows)\n```",
                    "均单 GMV 为 552.83 元。"], session=session)
    r1 = agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    r2 = agent.ask("均单是多少？")            # 不再 seed，复用同一命名空间
    assert r1.ok and r2.ok
    assert r2.trusted_values == {"total": 1658.5, "avg": 1658.5 / 3}

    fresh_agent = _agent([f"```python\n{GOOD_CODE}```", GOOD_ANSWER])
    res = fresh_agent.ask("总 GMV？", bootstrap_namespace={"rows": ROWS})
    assert res.trusted_values == {"total": 1658.5}   # 默认路径不携带历史


# ---- §9.2-2 派生闭包宽度可配置 ------------------------------------------------


def test_max_combo_default_allows_two_value_derivation():
    """默认 max_combo=3：两值和派生照常放行（语义宽度的回归钉）。"""
    agent = _agent(["```python\na = 300\nb = 400\n```", "合计为 700 元。"])
    res = agent.ask("合计多少？")
    assert res.ok and res.rounds == 1


def test_max_combo_one_rejects_two_value_derivation():
    """max_combo=1 时两值和不再放行，重试耗尽后诚实拒答——
    护栏收紧必须是显式配置，且收紧后仍走完整的拒答→反馈→重试循环。"""
    agent = _agent(["```python\na = 300\nb = 400\n```",
                    "合计为 700 元。", "合计为 700 元。", "合计为 700 元。"],
                   max_combo=1)
    res = agent.ask("合计多少？")
    assert not res.ok and len(res.rejections) == 3
