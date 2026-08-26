"""★ 幻觉数值校验器：归一化协议、ε 容差、派生链、拦截篡改。"""

from __future__ import annotations

import pytest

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


# ---- §9.2-2 派生链：语义守卫样本 + 性能悬崖 --------------------------------


def test_derived_difference_and_triple_sum_pass():
    """重写守卫样本：大数相消（两值差）与三值和必须照常放行——
    求值方式无论怎么改，这两类合法派生不得丢失。"""
    v = AnswerValidator()
    assert v.validate("距目标还差 1350000 元",
                      {"target": 5_000_000.0, "achieved": 3_650_000.0}).ok
    assert v.validate("三渠道合计 460",
                      {"x": 100.0, "y": 150.0, "z": 210.0}).ok


def test_derive_no_combinatorial_cliff_on_large_trusted_sets():
    """§9.2-2 性能回归钉：可信集数百变量时拒答路径不得组合爆炸。
    旧 O(n³) 枚举在 n=220 实测 ~2.5s 且随 n 三方恶化；上限取 1.2s——
    远低于旧行为、远高于新实现预期（毫秒级），只锁「悬崖消失」。
    拒答语义同时钉死：该数字确实不在闭包内。"""
    import time

    trusted = {f"v{i}": float(i) * 1.5 + 1.0 for i in range(220)}
    t0 = time.perf_counter()
    verdict = V.validate("该指标为 987654.321 元。", trusted)
    dt = time.perf_counter() - t0
    assert not verdict.ok
    assert dt < 1.2


# ---- 年份裸数字上下文（E/C 前置改进：先扩标定集 case 再改提取器） ----


def test_year_time_adverbial_not_a_claim(trusted):
    v = V.validate("2024 年上季度总 GMV 为 1250000 元", trusted)
    assert v.ok and v.unmatched == []


def test_year_with_space_and_suffix_still_suppressed(trusted):
    assert V.validate("截至 2024 年底用户 8000", trusted).ok
    assert V.validate("2023 年 Q1 为 300000", trusted).ok


def test_year_shaped_number_followed_by_unit_is_validated(trusted):
    """收窄口径守卫：'2024 元' 不是年份 → 照常校验并拦截。"""
    v = V.validate("总额为 2024 元", trusted)
    assert not v.ok and "2024" in v.unmatched


def test_year_shaped_number_without_year_suffix_is_validated(trusted):
    v = V.validate("目标锁定在 2030", trusted)
    assert not v.ok and "2030" in v.unmatched


def test_year_suppression_does_not_hide_real_tampering(trusted):
    v = V.validate("2024 年总 GMV 为 1312500 元", trusted)
    assert not v.ok and v.unmatched == ["1312500"]


# ---- 渲染精度舍入（诚实舍入≠幻觉；口径由标定集 good/bad-rounded 钉死） ----


def test_rounding_slack_by_display_precision():
    from datasage.answer import rounding_slack

    assert rounding_slack("24.04") == pytest.approx(0.005)
    assert rounding_slack("53.8%") == pytest.approx(0.0005)
    assert rounding_slack("30%") == pytest.approx(0.005)
    assert rounding_slack("650001") == pytest.approx(0.5)
    assert rounding_slack("1.25e6") == 0.0
    assert rounding_slack("$1,250,000.50") == pytest.approx(0.005)


def test_honest_rounding_passes(trusted):
    assert V.validate("客单价约 24.04 元", {"aov": 1_250_000 / 52_000}).ok


def test_offby_one_cent_beyond_rounding_blocked(trusted):
    """差 1 分超出 ±0.005：舍入容差不是篡改通行证。"""
    v = V.validate("客单价约 24.06 元", {"aov": 1_250_000 / 52_000})
    assert not v.ok


def test_integer_claim_off_by_one_yuan_blocked(trusted):
    v = V.validate("合计 650001", trusted)      # q1+q2=650000，±0.5 整数容差不放行
    assert not v.ok
