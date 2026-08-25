"""波动归因组件：LMDI 因子分解 + Shapley 维度贡献 vs 朴素逐维差分（提案 §4.5）。

方法论立场：为什么是 LMDI/Shapley 而不是拍脑袋按占比摊——
- LMDI：ΔlnY 在乘法因子间**无残差**分配（指数分解文献标准做法）；
- Shapley：对称性公理保证「换维度顺序结论不翻转」；
- naive：顺序伪影对照组——同一份数据换更新顺序给不同归因，展示为什么需要前两者。
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass


def _logmean(a: float, b: float) -> float:
    if abs(a - b) < 1e-15:
        return a
    return (b - a) / (math.log(b) - math.log(a))


@dataclass
class AttributionResult:
    contributions: dict[str, float]   # 各因子贡献（ln 空间或指标空间见函数）
    total_change: float
    residual: float


def lmdi_decompose(factors_before: dict[str, float],
                   factors_after: dict[str, float]) -> AttributionResult:
    """乘法因子 Y=∏xᵢ 的 LMDI 加法分解（指标空间）。

    cᵢ = L(Y₀,Y₁)·ln(x₁ᵢ/x₀ᵢ)，其中 L 为对数平均。
    恒等式 Σcᵢ = L·Σln(x₁ᵢ/x₀ᵢ) = L·ΔlnY = Y₁−Y₀ → **残差恒为 0**
    （这正是选 LMDI 而不是拍脑袋按占比摊的核心理由）。
    """
    names = list(factors_before)
    y0 = math.prod(factors_before[n] for n in names)
    y1 = math.prod(factors_after[n] for n in names)
    log_mean = _logmean(y0, y1)
    out = {n: log_mean * math.log(factors_after[n] / factors_before[n])
           for n in names}
    total = y1 - y0
    resid = total - sum(out.values())
    return AttributionResult(out, total, resid)


def shapley_contributions(factors_before: dict[str, float],
                          factors_after: dict[str, float]) -> AttributionResult:
    """乘法模型的 Shapley 归因（指标空间）：联盟 S = 前 i 个用 after、其余用 before。

    效率公理：Σφᵢ == F(after)-F(before)，精确枚举全排列（因子数 ≤4 时可行）。
    """
    names = sorted(factors_before)

    def value(active: frozenset[str]) -> float:
        prod = 1.0
        for n in names:
            prod *= factors_after[n] if n in active else factors_before[n]
        return prod

    base = value(frozenset())
    full = value(frozenset(names))
    phi = {n: 0.0 for n in names}
    n = len(names)
    for perm in itertools.permutations(names):
        active: set[str] = set()
        prev = base
        for name in perm:
            active.add(name)
            cur = value(frozenset(active))
            phi[name] += (cur - prev) / math.factorial(n)
            prev = cur
    total = full - base
    resid = total - sum(phi.values())
    return AttributionResult(phi, total, resid)


def naive_sequential(factors_before: dict[str, float],
                     factors_after: dict[str, float],
                     order: list[str]) -> AttributionResult:
    """朴素逐维差分（对照组）：按 order 逐个把因子从 before 换成 after。

    贡献 = 相邻两步的 F 之差 → **依赖更新顺序**，交互项被顺序隐式吞掉。
    """
    names = list(factors_before)
    current = dict(factors_before)

    def f(state: dict[str, float]) -> float:
        return math.prod(state[n] for n in names)

    out: dict[str, float] = {}
    prev = f(current)
    for name in order:
        current[name] = factors_after[name]
        cur = f(current)
        out[name] = cur - prev
        prev = cur
    total = f(factors_after) - f(factors_before)
    resid = total - sum(out.values())
    return AttributionResult(out, total, resid)
