"""CLI 冒烟：`ask`（默认 --offline）端到端 EXIT 0。

守卫 §9.2-12 接线后的回归：画像摘要改走 profiler 自动管线后，
拒答→重试→放行全链路仍确定性成立。
"""

from __future__ import annotations

from typer.testing import CliRunner


def test_ask_offline_exits_zero():
    from datasage.cli import app

    result = CliRunner().invoke(app, ["ask"])
    assert result.exit_code == 0
    assert "拒答" in result.output                   # 幻觉拦截记录可见
    assert "grounded" in result.output               # 最终放行
    assert "1774.6" in result.output                 # 被拦的 ×1.07 美化数字在案
