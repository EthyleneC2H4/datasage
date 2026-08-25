"""内核捕获：iopub 四类消息、可信源边界、错误后状态。"""

from __future__ import annotations

from datasage.kernel_capture import FakeKernel, Session, TrustedValues


def test_execute_result_registers_trusted_values():
    k = FakeKernel()
    msgs = k.execute("a = 10\nb = a * 2\n")
    assert [m.type for m in msgs] == ["execute_result", "execute_result"]
    tv = TrustedValues()
    tv.register_from(msgs)
    assert tv.values() == {"a": 10.0, "b": 20.0}


def test_stream_is_not_trusted():
    """规约核心：print/stdout 不入可信集——幻觉温床必须从架构上隔离。"""
    s = Session()
    msgs = s.run("x = 5\nprint('total is 999999')\n")
    kinds = [m.type for m in msgs]
    assert "stream" in kinds
    assert s.trusted.values() == {"x": 5.0}


def test_error_message_stops_cell_and_no_binding():
    s = Session()
    msgs = s.run("ok_var = 1\nbad = undefined_name + 1\never = 2\n")
    err = [m for m in msgs if m.type == "error"]
    assert err and "not defined" in err[0].content["evalue"]
    assert "ever" not in s.trusted.values()          # 出错行之后的语句未执行
    assert "ok_var" in s.trusted.values()


def test_display_data_captured():
    msgs = FakeKernel().execute("show(chart_1)\n")
    assert msgs[0].type == "display_data"
    assert msgs[0].content["format"] == "image/png"


def test_syntax_error_reported():
    msgs = FakeKernel().execute("just words here\n")
    assert msgs[0].type == "error"
    assert msgs[0].content["ename"] == "SyntaxError"


def test_register_from_is_idempotent_on_count():
    tv = TrustedValues()
    k = FakeKernel()
    msgs = k.execute("v = 3\n")
    first = tv.register_from(msgs)
    second = tv.register_from(msgs)
    assert (first, second) == (1, 0)
    assert tv.values() == {"v": 3.0}


def test_session_binds_kernel_and_trusted(session):
    assert set(session.kernel.namespace) == set(TRUSTED_KEYS := session.trusted.values())
    assert TRUSTED_KEYS["conv_rate"] == 0.034


def test_kernel_deterministic_across_instances():
    r1 = FakeKernel().execute("t = 1250000 / 8000\n")
    r2 = FakeKernel().execute("t = 1250000 / 8000\n")
    assert r1[0].content == r2[0].content
