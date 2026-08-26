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
    assert res.ok and res.rounds >= 1


# ---- §9.2-13 episode 记录统一：harness 与 agent 同口径 -----------------------


def test_episode_result_field_contract_unified_with_agent():
    """口径统一契约：EpisodeResult 字段名与 AgentResult 对齐
    （ok / answer / rounds / rejections 列表）；correct/final_answer/
    rejected_once 布尔旧名退役，杜绝两套词汇并存。"""
    import dataclasses

    from datasage.harness import EpisodeResult

    names = {f.name for f in dataclasses.fields(EpisodeResult)}
    assert {"qid", "ok", "hallucinated_numbers", "rounds",
            "rejections", "answer"} <= names
    assert not names & {"correct", "final_answer", "rejected_once"}


def test_agent_episode_runs_real_pipeline_and_hits_gold():
    """agent 臂接入三件套：ScriptedLLM 驱动真 GroundedAgent 流水线
    （静态门禁→内核执行→校验器），产出统一 EpisodeResult。ON 臂全绿。"""
    from datasage.evalset import build_eval_tasks
    from datasage.harness import agent_episode

    ep = agent_episode(build_eval_tasks()[0], validator_on=True)
    assert ep.ok and ep.hallucinated_numbers == 0 and ep.rounds == 1
    assert not ep.rejections


def test_agent_episode_off_arm_ships_hallucinated_answer():
    """agent 臂 OFF（祈祷组）：校验器关闭时 ×1.07 美化答案直接出——
    exact-match 崩塌且幻觉计数 >0，与 scripted 臂同一指标口径。"""
    from datasage.evalset import build_eval_tasks
    from datasage.harness import agent_episode

    ep = agent_episode(build_eval_tasks()[0], validator_on=False)
    assert not ep.ok and ep.hallucinated_numbers > 0


def test_aggregate_episodes_accepts_mixed_arms():
    """聚合助手吃统一 EpisodeResult 列表——scripted 与 agent 两臂可同表出报告。"""
    from datasage.evalset import build_eval_tasks
    from datasage.harness import agent_episode, aggregate_episodes

    eps = [agent_episode(t, validator_on=True) for t in build_eval_tasks()[:3]]
    report = aggregate_episodes(eps)
    assert report.n == 3 and report.exact_match_rate == 1.0
    assert report.avg_hallucinated_numbers == 0.0


def test_render_report_includes_agent_arm():
    from datasage.evalset import render_report

    md = render_report()
    assert "agent 臂" in md


# ---- §9.1-1 真模型消融臂：real_llm_episode / run_real_ablation ----------------
# 测试全程 ScriptedLLM 打桩（离线确定性）；真 backend 只在实跑时经 CLI 注入。


def test_real_llm_episode_runs_pipeline_and_profile_carries_seed_values():
    """真模型臂：probe 出任务命名空间作 bootstrap 种子（不入可信集），planner
    提示的数据画像携带种子取值——与生产 ask 流程同一装配语义。"""
    from datasage.harness import TASKS, real_llm_episode
    from datasage.llm import ScriptedLLM

    llm = ScriptedLLM(["```python\nmine = q1 + q2\n```",
                       "上半年合计 GMV 为 650000 元。"])
    ep = real_llm_episode(TASKS[1], llm)
    assert ep.ok and ep.hallucinated_numbers == 0 and ep.rounds == 1
    first_user = next(m.content for m in llm.calls[0] if m.role == "user")
    assert "q1" in first_user and "300000" in first_user


def test_real_llm_episode_off_arm_ships_hallucinated_answer():
    """OFF（祈祷组）真模型口径：校验器关闭时美化数字直接出答案，
    exact-match 崩塌且幻觉计数 >0——消融分叉在真流水线上同样成立。"""
    from datasage.harness import TASKS, real_llm_episode
    from datasage.llm import ScriptedLLM

    llm = ScriptedLLM(["```python\nmine = q1 + q2\n```",
                       "上半年合计 GMV 为 695500 元。"])       # 650000 × 1.07
    ep = real_llm_episode(TASKS[1], llm, validator_on=False)
    assert not ep.ok and ep.hallucinated_numbers >= 1


def test_run_real_ablation_writes_transcripts_and_reports(tmp_path):
    """双臂跑批：ON/OFF 各出 SuiteReport，逐题 JSONL 落盘供标定集采语料
    （§9.1-2），记录字段足以还原每题的代码/答案/拒答轨迹。"""
    import json

    from datasage.harness import Task, run_real_ablation
    from datasage.llm import ScriptedLLM

    vals = [(300000.0, 350000.0), (120.5, 80.25), (9.9, 0.1)]
    tasks = [
        Task(qid=f"h{i}", question="两项合计是多少？",
             code=f"x = {a!r}\ny = {b!r}\ns = x + y\n",
             answer_template="{s}", gold=a + b)
        for i, (a, b) in enumerate(vals)
    ]

    def factory(validator_on: bool):
        responses = []
        for a, b in vals:
            total = a + b
            shown = total if validator_on else total * 1.07
            responses += ["```python\ntotal = x + y\n```", f"合计为 {shown} 元。"]
        return ScriptedLLM(responses)

    reports = run_real_ablation(tasks, factory, tmp_path)
    assert set(reports) == {"on", "off"}
    assert reports["on"].n == len(tasks) and reports["on"].exact_match_rate == 1.0
    assert reports["off"].exact_match_rate < 1.0
    lines = (tmp_path / "transcripts_on.jsonl").read_text().splitlines()
    assert len(lines) == len(tasks)
    rec = json.loads(lines[0])
    assert {"qid", "arm", "question", "code", "answer", "ok_agent", "correct",
            "hallucinated_numbers", "rounds", "rejections"} <= set(rec)


def test_run_real_ablation_survives_per_episode_failure(tmp_path):
    """单题异常（如限流重试耗尽）不得炸整批：该题记为失败 episode 并在
    transcript 里带 error 字段，其余题照常完成。"""
    import json

    from datasage.harness import Task, run_real_ablation
    from datasage.llm import ScriptedLLM

    vals = [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0)]
    tasks = [
        Task(qid=f"h{i}", question="两项合计是多少？",
             code=f"x = {a!r}\ny = {b!r}\ns = x + y\n",
             answer_template="{s}", gold=a + b)
        for i, (a, b) in enumerate(vals)
    ]

    def factory(validator_on: bool):
        # 只给前两题的脚本：第三题队列耗尽抛 AssertionError
        responses = []
        for a, b in vals[:2]:
            responses += ["```python\ntotal = x + y\n```", f"合计为 {a + b} 元。"]
        return ScriptedLLM(responses)

    reports = run_real_ablation(tasks, factory, tmp_path)
    assert reports["on"].n == 3                       # 三题都有记录
    assert reports["on"].exact_match_rate < 1.0       # 第三题失败计入
    lines = (tmp_path / "transcripts_on.jsonl").read_text().splitlines()
    assert len(lines) == 3
    last = json.loads(lines[-1])
    assert last["ok_agent"] is False and last.get("error")
    assert json.loads(lines[0])["correct"] is True    # 好题不受殃及
