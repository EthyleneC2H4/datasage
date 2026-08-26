"""评测集测试：gold 由内核计算、模板变量直传、ON/OFF 消融行为符合预期。"""

from __future__ import annotations

from datasage.evalset import build_eval_tasks, render_report
from datasage.harness import evaluate


def test_evalset_size_and_unique_ids():
    tasks = build_eval_tasks()
    assert len(tasks) >= 14
    qids = [t.qid for t in tasks]
    assert len(qids) == len(set(qids))


def test_evalset_expanded_to_roadmap_scale():
    """§9.1-3：评测集从 17 题扩容进 30–50 题区间（base 3 + 业务风 _SPECS），
    且扩容后全量仍满足 ON 臂纪律（由本文件其余行为测试共同保证）。"""
    from datasage.harness import TASKS

    full_set = list(TASKS) + build_eval_tasks()
    assert 30 <= len(full_set) <= 50


def test_gold_computed_by_kernel_not_hand_copied():
    """每个任务的 gold 必须等于干净会话内核重算的可信值（可独立复算）。"""
    from datasage.kernel_capture import Session

    for t in build_eval_tasks():
        s = Session()
        s.run(t.code)
        vals = list(s.trusted.values().values())
        assert any(abs(v - t.gold) <= 1e-9 * max(1.0, abs(v)) for v in vals), t.qid


def test_validator_on_arm_all_correct_and_zero_hallucination():
    report = evaluate(validator_on=True, tasks=build_eval_tasks())
    assert report.exact_match_rate == 1.0
    assert report.avg_hallucinated_numbers == 0.0


def test_off_arm_hallucinations_caught_by_metric():
    """OFF 臂（×1.07 美化注入）：exact-match 崩、题均幻觉数显著大于 ON 臂。"""
    off = evaluate(validator_on=False, tasks=build_eval_tasks())
    on = evaluate(validator_on=True, tasks=build_eval_tasks())
    assert off.exact_match_rate < 0.2          # 全部被美化 → 几乎无精确命中
    assert off.avg_hallucinated_numbers > on.avg_hallucinated_numbers


def test_render_report_contains_three_metrics():
    md = render_report()
    assert "exact match" in md and "幻觉数值" in md and "OFF" in md
