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


def test_ask_accepts_max_combo_option():
    """--max-combo 接线冒烟（§9.2-2）：派生闭包宽度从 CLI 可调，离线闭环不受影响。"""
    from datasage.cli import app

    result = CliRunner().invoke(app, ["ask", "--max-combo", "1"])
    assert result.exit_code == 0


# ---- §9.1-1 真模型端点选择（zen 免费档接入）----------------------------------


def test_ask_rejects_unknown_backend():
    """backend 只允许 nemotron|zen——拼错在参数校验层就失败，不静默回退离线。"""
    from datasage.cli import app

    result = CliRunner().invoke(app, ["ask", "--no-offline", "--backend", "gpt4"])
    assert result.exit_code != 0


def test_ask_zen_without_key_exits_with_env_hint(monkeypatch):
    """选 zen 但没配 key：友好退出（exit 2）并指明环境变量，不裸抛。"""
    from datasage.cli import app

    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    result = CliRunner().invoke(app, ["ask", "--no-offline", "--backend", "zen"])
    # CliRunner 默认 standalone 捕获 SystemExit；显式检查异常码与输出
    if result.exception is not None:
        assert isinstance(result.exception, SystemExit)
        assert result.exception.code == 2
    assert "OPENCODE_API_KEY" in result.output


def test_ask_zen_paid_model_rejected_at_construction(monkeypatch):
    """付费模型 ID 传入 zen：白名单门禁在构造期拒绝，CLI 渲染为友好错误
    （免费红线是结构约束，CLI 不给它变成 traceback 的机会）。"""
    from datasage.cli import app

    monkeypatch.setenv("OPENCODE_API_KEY", "dummy-for-construction-gate")
    result = CliRunner().invoke(
        app, ["ask", "--no-offline", "--backend", "zen", "--model", "claude-opus-5"])
    if result.exception is not None:
        assert isinstance(result.exception, SystemExit)
        assert result.exception.code == 2
    assert "免费" in result.output
