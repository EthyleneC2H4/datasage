"""真内核（jupyter_client + ipykernel）测试：fake/real 可信集口径等价性。

依赖 datasage[kernel] extra；未安装则整文件 skip，离线默认路径不受影响。
Phase A DoD：同一批 GMV 分析代码在 fake 与 real 双跑产出一致的可信集；
TrustedValues.register_from 一行未改。
"""

from __future__ import annotations

import pytest

pytest.importorskip("jupyter_client")
pytest.importorskip("ipykernel")

from datasage.kernel_capture import Session  # noqa: E402
from datasage.real_kernel import parse_float_repr  # noqa: E402

pytestmark = pytest.mark.real_kernel

GMV_CODE = """
total_gmv = 1250000
q1 = 300000
q2 = 350000
users = 8000
"""
EXPECTED_TRUSTED = {
    "total_gmv": 1_250_000.0,
    "q1": 300_000.0,
    "q2": 350_000.0,
    "users": 8_000.0,
}


@pytest.fixture()
def real_session():
    s = Session(provider="real")
    yield s
    s.kernel.shutdown()


def test_fake_real_trusted_set_equivalence_on_gmv_code(real_session):
    """同一批 GMV 分析代码：fake 与 real 产出一致的可信集。"""
    fake = Session()
    fake.run(GMV_CODE)
    real_session.run(GMV_CODE)
    assert real_session.trusted.values() == EXPECTED_TRUSTED
    assert fake.trusted.values() == EXPECTED_TRUSTED


def test_real_kernel_derived_expr_enters_trusted(real_session):
    real_session.run(GMV_CODE)
    msgs = real_session.run("h1 = q1 + q2\nper_user = total_gmv / users\n")
    assert [m.content["variable"] for m in msgs] == ["h1", "per_user"]
    assert real_session.trusted.values() | EXPECTED_TRUSTED == (
        {**EXPECTED_TRUSTED, "h1": 650_000.0, "per_user": 156.25}
    )


def test_real_stream_is_not_trusted(real_session):
    """print 在真内核走 stream 消息——同样不得入可信集。"""
    msgs = real_session.run('print("hello")\nx = 42\n')
    kinds = [m.type for m in msgs]
    assert "stream" in kinds
    assert any(m.type == "stream" and "hello" in m.content["text"] for m in msgs)
    assert real_session.trusted.values() == {"x": 42.0}


def test_real_error_breaks_cell_but_keeps_prior_bindings(real_session):
    """error 断 cell：后续语句不执行、不入命名空间；错误前绑定仍可追溯。"""
    msgs = real_session.run("a = 1\nnope_defined_later + 1\nb = 2\n")
    assert any(m.type == "error" for m in msgs)
    assert real_session.trusted.values() == {"a": 1.0}
    assert "b" not in real_session.kernel.namespace


def test_real_non_numeric_binding_never_registered(real_session):
    """字符串/list 绑定不入可信集（TrustedValues 只收 float）。"""
    real_session.run("label = '上海'\nrows = [1, 2, 3]\nok_num = 7\n")
    assert real_session.trusted.values() == {"ok_num": 7.0}
    assert "label" not in real_session.trusted and "rows" not in real_session.trusted


def test_parse_float_repr_variants():
    assert parse_float_repr("1250000") == 1_250_000.0
    assert parse_float_repr("np.float64(3.14)") == 3.14
    assert parse_float_repr("np.int64(8000)") == 8000.0
    assert parse_float_repr("156.25") == 156.25
    assert parse_float_repr("1.25e6") == 1_250_000.0
    assert parse_float_repr("'上海'") is None
    assert parse_float_repr("[1, 2, 3]") is None
