"""画像/路由、沙箱热池、评测 harness 三件套。"""

from __future__ import annotations

from datasage.harness import TASKS, evaluate, exact_match, run_episode
from datasage.profiler import profile_csv, route
from datasage.sandbox_pool import COLD_MS, WARM_MS, SandboxPool

# ---- profiler / router ----


def test_profile_schema_and_missing(tmp_path, csv_content):
    p = tmp_path / "orders.csv"
    p.write_text(csv_content, encoding="utf-8")
    prof = profile_csv(p)
    assert prof.rows == 5
    kinds = {c.name: c.kind for c in prof.columns}
    assert kinds == {"order_id": "int", "city": "str", "gmv": "float",
                     "pay_type": "str"}
    city = next(c for c in prof.columns if c.name == "city")
    assert abs(city.missing_rate - 0.2) < 1e-9        # 1/5 缺失
    assert city.cardinality == 3                      # 上海/北京/深圳


def test_prompt_summary_has_no_raw_rows_beyond_head(tmp_path, csv_content):
    p = tmp_path / "orders.csv"
    p.write_text(csv_content, encoding="utf-8")
    text = profile_csv(p, sample_rows=2).summary_for_prompt()
    assert "sample_head:" in text and "missing=" in text
    assert text.count("wx") <= 2                      # 只出现采样 head 内


def test_route_small_file_to_pandas(tmp_path, csv_content):
    p = tmp_path / "orders.csv"
    p.write_text(csv_content, encoding="utf-8")
    decision = route(profile_csv(p))
    assert decision.engine == "pandas"


def test_route_huge_rowcount_to_duckdb():
    from datasage.profiler import TableProfile

    big = TableProfile(path="/data/big.csv", rows=2_000_000)   # 不落盘 100MB 文件
    decision = route(big)
    assert decision.engine == "duckdb"
    assert decision.est_size_mb > 100.0


def test_profile_records_mechanical_summary():
    """内存记录画像（§9.2-12）：schema/基数/缺失率/head 全部机械推导，
    替代 cli ask 里手写的画像字符串——单一来源，杜绝手写漂移。"""
    from datasage.profiler import profile_records

    rows = [
        {"city": "上海", "gmv": 299.5},
        {"city": "", "gmv": 159.0},
        {"city": "上海", "gmv": 1200.0},
    ]
    prof = profile_records("orders.csv", rows)
    assert prof.rows == 3
    cols = {c.name: c for c in prof.columns}
    assert cols["city"].kind == "str" and cols["gmv"].kind == "float"
    assert abs(cols["city"].missing_rate - 1 / 3) < 1e-9
    text = prof.summary_for_prompt()
    assert "table: orders.csv" in text and "rows=3" in text
    assert "- city [str]" in text and "- gmv [float]" in text
    assert "sample_head:" in text


def test_profile_records_heterogeneous_keys_and_head_contract():
    """异构键：键缺席与 None 都计缺失（分母恒为记录数）；head 全字符串化
    （守 TableProfile.head 的 dict[str, str] 契约，且与调用方数据无别名）。"""
    from datasage.profiler import profile_records

    rows = [
        {"city": "上海", "gmv": 299.5, "vip": True},
        {"gmv": 159.0},                    # 缺 city/vip 键 → 均计缺失
        {"city": "北京", "gmv": None},     # None → gmv 计缺失
    ]
    prof = profile_records("orders.csv", rows)
    cols = {c.name: c for c in prof.columns}
    assert abs(cols["city"].missing_rate - 1 / 3) < 1e-9
    assert abs(cols["vip"].missing_rate - 2 / 3) < 1e-9   # 键缺席 = 缺失（分母=记录数）
    assert abs(cols["gmv"].missing_rate - 1 / 3) < 1e-9
    assert cols["vip"].kind == "str" and cols["vip"].cardinality == 1
    assert all(isinstance(v, str) for row in prof.head for v in row.values())
    assert cols["gmv"].cardinality == 2


# ---- sandbox pool ----


def test_warm_acquire_then_cold_when_drained():
    pool = SandboxPool(size=2)
    l1, l2 = pool.acquire(), pool.acquire()
    assert l1.warm and l2.warm and l1.latency_ms == WARM_MS
    l3 = pool.acquire()
    assert not l3.warm and l3.latency_ms == COLD_MS   # 池空 → 冷启动代价
    l1.release()
    l4 = pool.acquire()
    assert l4.warm                                    # 回收后再次热取
    stats = pool.stats()
    assert stats["cold"] == 1 and stats["warm"] == 3


def test_release_returns_same_instance():
    pool = SandboxPool(size=1)
    lease = pool.acquire()
    sid = lease.sandbox.sandbox_id
    lease.release()
    assert pool.acquire().sandbox.sandbox_id == sid


# ---- harness：exact-match + 幻觉率 + on/off 消融 ----


def test_exact_match_normalization():
    assert exact_match("总 GMV 为 $1,250,000", 1_250_000.0)
    assert not exact_match("总 GMV 为 1337500", 1_250_000.0)


def test_validator_on_grounded_answers_all_correct():
    report = evaluate(validator_on=True)
    assert report.exact_match_rate == 1.0
    assert report.avg_hallucinated_numbers == 0.0


def test_validator_off_ships_hallucinated_numbers():
    report = evaluate(validator_on=False)
    assert report.avg_hallucinated_numbers > 0        # 无护栏臂数字被「美化」
    assert report.exact_match_rate < evaluate(True).exact_match_rate


def test_episode_rejection_retry_rounds():
    res = run_episode(TASKS[0], validator_on=True)
    assert res.correct and res.rounds >= 1
