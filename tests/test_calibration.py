"""校验器自检标定集：60 例（2026-08-26 自真模型语料扩容），误报率/漏报率必须为 0。"""

from __future__ import annotations

from datasage.answer import AnswerValidator
from datasage.calibration import build_cases, evaluate_validator


def test_calibration_set_has_60_balanced_cases():
    cases = build_cases()
    n_pass = sum(1 for c in cases if c.expect_pass)
    assert len(cases) == 60
    assert n_pass == 30


def test_real_corpus_cases_individual_verdicts():
    """§9.1-2 扩容样例逐一钉判定——全部取自 nemotron-3-ultra-free
    2026-08-26 消融实录的表述形态，未来回归必须指名道姓地坏。"""
    validator = AnswerValidator()
    cases = {c.name: c for c in build_cases()}
    # ---- 真模型诚实表述形态：放行 ----
    for name in ("good-real-float-suffix", "good-real-full-precision",
                 "good-real-percent-render", "good-real-cjk-adjacent",
                 "good-real-raw-ratio"):
        c = cases[name]
        assert validator.validate(c.answer_text, c.trusted).ok, \
            f"{name} 应放行: {c.answer_text}"
    # ---- 真实滑点形态：拦截 ----
    for name in ("bad-real-context-citation", "bad-real-near-miss-pct",
                 "bad-real-full-precision-tamper", "bad-real-float-suffix-tamper",
                 "bad-real-scale-distortion"):
        c = cases[name]
        assert not validator.validate(c.answer_text, c.trusted).ok, \
            f"{name} 应拦截: {c.answer_text}"


def test_validator_zero_false_rates_on_calibration():
    report = evaluate_validator()
    assert report["false_positive_rate"] == 0.0, report["failures"]
    assert report["false_negative_rate"] == 0.0, report["failures"]
    assert not report["failures"]


def test_calibration_covers_all_mechanisms():
    cases = build_cases()
    notes = " ".join(c.note for c in cases)
    for mechanism in ("格式", "派生", "容差", "篡改", "凭空"):
        assert mechanism in notes, f"标定集缺少 {mechanism} 类样例"


def test_specific_tamper_is_blocked_and_specific_variant_passes():
    validator = AnswerValidator()
    cases = {c.name: c for c in build_cases()}
    assert not validator.validate(
        cases["bad-tamper-0"].answer_text, cases["bad-tamper-0"].trusted
    ).ok
    assert validator.validate(
        cases["good-format-0"].answer_text, cases["good-format-0"].trusted
    ).ok
