"""DuckDB 下推测试（Phase D）：小合成文件 + 参数化阈值，确定性离线。

覆盖：机械翻译 SQL 生成（含未知列/非法函数拒绝）、下推结果与 pandas 基线一致、
结果经 execute_result 等价物入 TrustedValues、路由参数化触发。
"""

from __future__ import annotations

from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

from datasage.profiler import (  # noqa: E402
    count_rows_fast,
    profile_csv,
    profile_csv_sampled,
    route,
)
from datasage.pushdown import (  # noqa: E402
    AggSpec,
    build_pushdown_sql,
    pandas_baseline,
    pushdown_to_trusted,
    run_pushdown,
)

SMALL_CSV = """order_id,city_id,qty,price,discount
1,上海,2,100.0,0.10
2,北京,1,50.5,0.00
3,上海,3,20.0,0.50
4,北京,4,10.0,0.25
5,深圳,5,8.0,0.00
"""

EXPR = "qty*price*(1-discount)"


@pytest.fixture()
def csv_path(tmp_path) -> Path:
    p = tmp_path / "orders.csv"
    p.write_text(SMALL_CSV, encoding="utf-8")
    return p


def test_build_sql_mechanical_translation(csv_path):
    prof = profile_csv(csv_path)
    sql = build_pushdown_sql(prof, group_by="city_id", aggs=[AggSpec("sum", EXPR)])
    assert 'GROUP BY "city_id"' in sql
    assert f"sum({EXPR})" in sql
    assert "read_csv" in sql
    assert "'qty': 'BIGINT'" in sql          # 列类型来自画像 schema 机械翻译
    assert "'price': 'DOUBLE'" in sql


def test_build_sql_rejects_unknown_column_and_func(csv_path):
    prof = profile_csv(csv_path)
    with pytest.raises(ValueError, match="画像 schema"):
        build_pushdown_sql(prof, group_by="not_a_col")
    with pytest.raises(ValueError, match="聚合列不在画像 schema"):
        build_pushdown_sql(prof, aggs=[AggSpec("sum", "secret_col*qty")])
    with pytest.raises(ValueError, match="不允许的聚合函数"):
        build_pushdown_sql(prof, aggs=[AggSpec("median", "qty")])
    with pytest.raises(ValueError, match="非法字符"):
        build_pushdown_sql(prof, aggs=[AggSpec("sum", 'qty"); drop table x;--')])


def test_pushdown_matches_pandas_baseline(csv_path):
    """同一口径下推与 pandas 全量逐值一致（相对容差内）。"""
    prof = profile_csv(csv_path)
    sql = build_pushdown_sql(prof, group_by="city_id", aggs=[AggSpec("sum", EXPR)])
    msgs = run_pushdown(sql)
    pushed = {m.content["variable"]: m.content["value"] for m in msgs}
    base = pandas_baseline(csv_path, "city_id", ("qty", "price", "discount"))
    assert set(pushed) == set(base)
    eps = 1e-9
    for k in pushed:
        assert abs(pushed[k] - base[k]) <= eps * max(1.0, abs(base[k]))


def test_pushdown_results_enter_trusted_protocol(csv_path):
    """SQL 结果以 execute_result 等价物登记——可信源边界不因引擎松动。"""
    prof = profile_csv(csv_path)
    sql = build_pushdown_sql(prof, group_by="city_id",
                             aggs=[AggSpec("sum", EXPR), AggSpec("count", "*")])
    tv = pushdown_to_trusted(sql)
    assert len(tv.provenance) > 0
    assert all(src == "execute_result" for _, src in tv.provenance)
    vals = tv.values()
    # 上海净额: 2*100*0.9 + 3*20*0.5 = 180+30 = 210；各组计数 2/2/1 合计 5 行
    assert any(abs(v - 210.0) <= 1e-9 for v in vals.values())
    counts = sorted(v for k, v in vals.items() if k.startswith("agg_1_"))
    assert len(counts) == 3 and sum(counts) == 5.0


def test_scalar_aggregate_single_row(csv_path):
    prof = profile_csv(csv_path)
    sql = build_pushdown_sql(prof, aggs=[AggSpec("count", "*")])
    msgs = run_pushdown(sql)
    assert len(msgs) == 1 and msgs[0].content["value"] == 5.0


def test_route_threshold_parameterized_triggers_duckdb(csv_path):
    """小文件 + 参数化阈值 → duckdb 路径可测（大文件路径的确定性替身）。"""
    prof = profile_csv(csv_path)
    decision = route(prof, threshold_mb=0.000001)
    assert decision.engine == "duckdb"
    decision2 = route(prof, threshold_mb=1e9)
    assert decision2.engine == "pandas"


def test_sampled_profile_matches_full_profile_on_schema(csv_path):
    """采样画像与全量画像 schema 一致、行数一致（小文件下无采样损失）。"""
    full = profile_csv(csv_path)
    sampled = profile_csv_sampled(csv_path)
    assert [(c.name, c.kind) for c in sampled.columns] == \
           [(c.name, c.kind) for c in full.columns]
    assert sampled.rows == full.rows == 5
    assert count_rows_fast(csv_path) == 5
