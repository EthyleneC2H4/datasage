"""校验器自检标定集：50 例，误报率/漏报率必须为 0。"""

from __future__ import annotations

from datasage.answer import AnswerValidator
from datasage.calibration import build_cases, evaluate_validator


def test_calibration_set_has_50_balanced_cases():
    cases = build_cases()
    n_pass = sum(1 for c in cases if c.expect_pass)
    assert len(cases) == 50
    assert n_pass == 25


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
