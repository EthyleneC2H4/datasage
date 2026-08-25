"""★ 幻觉数值校验器：归一化协议、ε 容差、派生链、拦截篡改。"""

from __future__ import annotations

from datasage.answer import (
    AnswerValidator,
    candidate_values,
    extract_numbers,
    normalize_number,
)

V = AnswerValidator()


def test_extract_numbers_basic():
    assert extract_numbers("GMV 为 $1,250,000，占比 24%") == ["1,250,000", "24%"]


def test_extract_skips_identifier_digits():
    """「Q2」「v1.2」里的数字不是数据主张，不提取；中文无空格邻接不受影响。"""
    assert extract_numbers("Q2 环比增加 50000") == ["50000"]
    assert extract_numbers("升级到 v1.2 后为1250000元") == ["1250000"]


def test_normalize_variants():
    assert normalize_number("$1,250,000") == 1_250_000.0
    assert normalize_number("34%") == 0.34
    assert normalize_number("1250000 元") == 1_250_000.0
    assert normalize_number("1.25e6") == 1_250_000.0
    assert normalize_number("usd300") == 300.0
    assert normalize_number("---") is None


def test_candidate_values_percent_dual_semantics():
    cands = candidate_values("24%")
    assert any(abs(c - 0.24) < 1e-12 for c in cands)
    assert any(abs(c - 24.0) < 1e-12 for c in cands)


def test_exact_value_passes(trusted):
    v = V.validate("总 GMV 为 1250000 元", trusted)
    assert v.ok and not v.derivations


def test_format_variant_passes_without_derivation(trusted):
    v = V.validate("总 GMV 为 $1,250,000（USD）", trusted)
    assert v.ok and v.derivations == []


def test_relative_epsilon_tolerance():
    trusted = {"y": 1_000_000.0}
    assert V.validate("结果约 1000000.5", trusted).ok        # Δ0.5 ≤ ε·|y|=1
    assert not V.validate("结果约 1000002.0", trusted).ok     # Δ2 > 1


def test_tampered_number_rejected(trusted):
    v = V.validate("上季度总 GMV 为 1337500 元。", trusted)   # ×1.07 美化
    assert not v.ok and v.unmatched == ["1337500"]
    assert v.reasons


def test_derived_sum_passes_with_audit(trusted):
    v = V.validate("上半年合计 650000 元", trusted)           # q1+q2
    assert v.ok
    assert v.derivations and "+" in v.derivations[0]


def test_derived_ratio_and_product_pass(trusted):
    assert V.validate("人均 GMV 约 156.25 元", trusted).ok     # total/users
    assert V.validate("两倍用户目标为 16000", trusted).ok      # users*2


def test_percent_of_derivation(trusted):
    v = V.validate("Q1 占比 24%", trusted)                    # 0.24 = q1/total
    assert v.ok and any("/" in d for d in v.derivations)


def test_empty_trusted_rejects_anything():
    assert not V.validate("结论是 42", {}).ok


def test_non_numeric_text_needs_no_validation(trusted):
    v = V.validate("结论：GMV 创新高", trusted)
    assert v.ok                                              # 无数字 → 无可幻觉
