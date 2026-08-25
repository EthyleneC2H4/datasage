"""GroundedAgent × RealKernel 端到端（ROADMAP §9.2-1 必修项）：provider 注入口打通。

依赖 datasage[kernel] extra；未安装则整文件 skip，离线默认路径不受影响。
覆盖：
- 注入 Session(provider="real") 的 agent 端到端闭环：rows 经装配 cell 进真内核，
  分析代码正常执行、结果入可信集、grounded 答案放行；
- 拒答→重试闭环在真内核上同样成立；
- fake/real 同脚本双跑一致（agent 级等价性），seed 数据不入任一侧可信集。
"""

from __future__ import annotations

import pytest

pytest.importorskip("jupyter_client")
pytest.importorskip("ipykernel")

from datasage.agent import GroundedAgent  # noqa: E402
from datasage.kernel_capture import Session  # noqa: E402
from datasage.llm import ScriptedLLM  # noqa: E402

pytestmark = pytest.mark.real_kernel

ROWS = [
    {"city": "上海", "gmv": 299.5},
    {"city": "北京", "gmv": 159.0},
    {"city": "上海", "gmv": 1200.0},
]
GOOD_CODE = "total = sum(r['gmv'] for r in rows)\n"
GOOD_ANSWER = "总 GMV 为 1658.5 元。"
HALLUCINATED_ANSWER = "总 GMV 为 1774.6 元。"          # ×1.07 美化
PROFILE = "table: orders.csv  rows=3"


@pytest.fixture()
def real_session():
    s = Session(provider="real")
    yield s
    s.kernel.shutdown()


def _ask(responses: list[str], session: Session | None):
    agent = GroundedAgent(ScriptedLLM(responses), profile_summary=PROFILE,
                          session=session)
    return agent.ask("总 GMV 是多少？", bootstrap_namespace={"rows": ROWS})


def test_agent_end_to_end_on_real_kernel(real_session):
    res = _ask([f"```python\n{GOOD_CODE}```", GOOD_ANSWER], real_session)
    assert res.ok and res.rounds == 1 and res.planner_attempts == 1
    assert res.trusted_values == {"total": 1658.5}


def test_agent_rejection_retry_on_real_kernel(real_session):
    res = _ask([f"```python\n{GOOD_CODE}```",
                HALLUCINATED_ANSWER,
                GOOD_ANSWER], real_session)
    assert res.ok and res.rounds == 2
    assert len(res.rejections) == 1 and "1774.6" in res.rejections[0]


def test_planner_error_feedback_retry_on_real_kernel(real_session):
    undefined_code = "total = missing_var + 1\n"
    res = _ask([f"```python\n{undefined_code}```",
                f"```python\n{GOOD_CODE}```",
                GOOD_ANSWER], real_session)
    assert res.planner_attempts == 2 and res.ok


def test_fake_real_agent_parity(real_session):
    """同脚本双 provider：答案与可信集一致；seed 是输入数据，不入任一侧可信集。"""
    fake = Session()
    for s in (fake, real_session):
        res = _ask([f"```python\n{GOOD_CODE}```", GOOD_ANSWER], s)
        assert res.ok and res.answer == GOOD_ANSWER
        assert res.trusted_values == {"total": 1658.5}
        assert "rows" not in res.trusted_values


def test_real_float_seed_never_enters_trusted(real_session):
    """★ 可信源边界钉死（real 半边）：float seed 若被误登记即违规。

    list seed 本就永远入不了可信集（parse_float_repr 为 None），守不住回归——
    必须用 float seed 钉死「装配 ≠ 登记」：tax_rate 可供分析代码引用，
    但绝不进 TrustedValues。
    """
    real_session.seed_namespace({"rows": ROWS, "tax_rate": 0.13})
    assert real_session.trusted.values() == {}
    real_session.run("total = sum(r['gmv'] for r in rows)\n"
                     "with_tax = total * (1 + tax_rate)\n")
    assert real_session.trusted.values() == {
        "total": 1658.5, "with_tax": 1658.5 * 1.13,
    }


def test_real_seed_assembly_error_fails_loudly(real_session):
    """装配 cell 出错必须抛错而非静默半装配——不可信状态宁可失败不可含糊。"""
    with pytest.raises(RuntimeError, match="装配"):
        real_session.seed_namespace({"rows": ROWS, "bad": object()})
    assert real_session.trusted.values() == {}
