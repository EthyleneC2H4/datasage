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
