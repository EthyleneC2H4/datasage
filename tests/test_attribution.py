"""波动归因：LMDI 无残差、Shapley 对称性、naive 顺序伪影对照。"""

from __future__ import annotations

import math

from datasage.attribution import (
    lmdi_decompose,
    naive_sequential,
    shapley_contributions,
)

BEFORE = {"DAU": 80_000.0, "conv": 0.030, "arpu": 42.0}
AFTER = {"DAU": 92_000.0, "conv": 0.027, "arpu": 47.5}


def test_lmdi_residual_is_zero():
    """LMDI 恒等式：Σcᵢ = L·ΔlnY = Y₁−Y₀，残差仅剩浮点噪声。"""
    res = lmdi_decompose(BEFORE, AFTER)
    assert abs(res.residual) < 1e-6
    assert abs(sum(res.contributions.values()) - res.total_change) < 1e-6


def test_lmdi_hand_check_two_factors():
    """手工可验：F=x·y，x:2→4, y:5→5，Y₀=10→Y₁=20，L=10/ln2≈14.43。
    c_y=0（y 未动），c_x=L·ln2=Y₁−Y₀=20——全部变化归给唯一变动因子。"""
    res = lmdi_decompose({"x": 2.0, "y": 5.0}, {"x": 4.0, "y": 5.0})
    assert abs(res.contributions["y"]) < 1e-9
    assert abs(res.contributions["x"] - 10.0) < 1e-6
    assert abs(res.total_change - 10.0) < 1e-9


def test_lmdi_signs_match_factor_moves():
    res = lmdi_decompose(BEFORE, AFTER)
    assert res.contributions["DAU"] > 0          # DAU 上升 → 正贡献
    assert res.contributions["conv"] < 0         # 转化率下降 → 负贡献
    assert res.contributions["arpu"] > 0
    expected_total = math.prod(AFTER.values()) - math.prod(BEFORE.values())
    assert abs(res.total_change - expected_total) < 1e-6


def test_shapley_efficiency_and_symmetry():
    res = shapley_contributions(BEFORE, AFTER)
    assert abs(res.residual) < 1e-6              # 效率公理：Σφᵢ == ΔF
    assert abs(sum(res.contributions.values()) - res.total_change) < 1e-6
    # 对称性：交换两个相同变化的因子，贡献互换
    b = {"x": 10.0, "y": 20.0}
    a = {"x": 30.0, "y": 60.0}                   # x、y 都 ×3
    sym = shapley_contributions(b, a)
    assert abs(sym.contributions["x"] - sym.contributions["y"]) < 1e-6


def test_naive_order_artifact_exists():
    """同一份数据换更新顺序 → naive 归因不同：这正是需要 LMDI/Shapley 的证据。"""
    order_a = naive_sequential(BEFORE, AFTER, ["DAU", "conv", "arpu"])
    order_b = naive_sequential(BEFORE, AFTER, ["arpu", "conv", "DAU"])
    gap = abs(order_a.contributions["DAU"] - order_b.contributions["DAU"])
    assert gap > 1.0                             # 交互项被顺序隐式吞掉
    # 但两者都满足总量守恒（伪影在分配不在总量）
    for res in (order_a, order_b):
        assert abs(res.residual) < 1e-6


def test_shapley_stable_under_relabeling():
    names = list(BEFORE)
    r1 = shapley_contributions(BEFORE, AFTER)
    reordered_b = {k: BEFORE[k] for k in reversed(names)}
    reordered_a = {k: AFTER[k] for k in reversed(names)}
    r2 = shapley_contributions(reordered_b, reordered_a)
    for k in names:
        assert abs(r1.contributions[k] - r2.contributions[k]) < 1e-6


def test_no_change_zero_attribution():
    same = dict(BEFORE)
    for fn in (lmdi_decompose, shapley_contributions):
        res = fn(same, dict(BEFORE))
        assert all(abs(v) < 1e-12 for v in res.contributions.values())


def test_two_factor_hand_check():
    """手工可验：F=x·y，x:1→3, y:1→2，ΔF=5。
    纯效应：x 贡 2、y 贡 1；交互项 2 由对称性平分 → φx=3, φy=2。"""
    phi = shapley_contributions({"x": 1.0, "y": 1.0}, {"x": 3.0, "y": 2.0})
    assert abs(phi.contributions["x"] - 3.0) < 1e-9
    assert abs(phi.contributions["y"] - 2.0) < 1e-9
