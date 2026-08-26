"""★ 幻觉数值校验器 —— grounded answers 的守门人（提案 §4.1 规约的落地）。

三条边界：
1. 可信源边界：只信 execute_result 绑定的变量（kernel_capture.TrustedValues）；
2. 归一化协议：千分位/货币符号/百分号剥离 + 相对容差 ε=1e-6（浮点求和顺序差异）；
3. 派生链追溯：最终值可追溯为若干可信值的算术组合时放行，组合式记入审计日志。

校验器自身可靠性由 calibration 模块的 50 例标定集量化（误报率/漏报率）。
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

EPS = 1e-6

# 数字提取：支持 1,234,567.89 / $12 / 34% / 1.25e6 / -5.2 等。
# 前置守卫 (?<![A-Za-z0-9_.])：跳过标识符里的数字（"Q2"/"v1.2" 不是数据主张）；
# 用显式 ASCII 类而非 \w——Python 的 \w 含 CJK，会误杀「为1250000」这种无空格文本。
NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])-?\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?%?"
)

# 年份上下文：纯 19xx/20xx 整数且紧跟「年」（允许空格）→ 时间状语而非数据主张。
# 收窄口径的刻意取舍：只认紧跟「年」——「2024 元」「目标 2030」等仍照常校验，
# 由标定集 bad-year-guard-* 守卫样本钉死不放走幻觉。
_YEAR_TOKEN_RE = re.compile(r"^(19|20)\d{2}$")
_YEAR_FOLLOW_RE = re.compile(r"\s*年")

_STRIP_UNITS_RE = re.compile(
    r"[$¥€£%,]|usd|cny|eur|元", re.IGNORECASE
)


def normalize_number(token: str) -> float | None:
    """' $1,250,000.50 ' → 1250000.5；'34%' → 0.34（百分号语义归一）。

    返回 None 表示不是可解析数字。
    """
    cleaned = _STRIP_UNITS_RE.sub("", token.strip()).strip()
    if not cleaned or not re.search(r"\d", cleaned):
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if token.strip().endswith("%"):
        return val / 100.0
    return val


def candidate_values(token: str) -> list[float]:
    """一个数字 token 的候选语义值集合。

    '%' 结尾同时给 [折算值, 字面值]（'24%' 既可能指 0.24 也可能指口径里的 24）
    ——这是刻意用小概率的漏报风险换误报率下降的取舍，由标定集量化兜底。
    """
    raw = normalize_number(token)
    if raw is None:
        return []
    out = [raw]
    if token.strip().endswith("%"):
        out.append(raw * 100.0)
    else:
        out.append(raw / 100.0)
    seen: list[float] = []
    for v in out:
        if not any(abs(v - s) <= EPS * max(1.0, abs(s)) for s in seen):
            seen.append(v)
    return seen


def extract_numbers(text: str) -> list[str]:
    return NUM_RE.findall(text)


def iter_number_matches(text: str) -> "list[re.Match[str]]":
    return list(NUM_RE.finditer(text))


def is_year_context(token: str, text: str, match_end: int) -> bool:
    """'2024 年' 形态 → 时间状语，不是数据主张（改进前该类合法表述被误拦）。"""
    return bool(_YEAR_TOKEN_RE.match(token)) and \
        bool(_YEAR_FOLLOW_RE.match(text, match_end))


_DECIMALS_RE = re.compile(r"\.(\d+)")


def rounding_slack(token: str) -> float:
    """答案自身显示精度允许的舍入容差：±0.5·10^(-小数位)·单位。

    '24.04 元' → 0.005；'53.8%' → 0.5·0.1/100=0.0005；'650001' → 0.5；
    科学计数法无显示精度语义 → 0。设计动机：模板 :.1%/:.2f 的诚实舍入
    不是幻觉——但容差由**答案自己声明的小数位**决定，篡改一个整数元
    （±0.5 之外）仍然必拦，标定集 good-rounded-*/bad-rounded-guard-* 钉口径。
    """
    core = token.strip()
    pct = core.endswith("%")
    if pct:
        core = core[:-1]
    core = core.replace(",", "").strip()
    if "e" in core.lower():
        return 0.0
    m = _DECIMALS_RE.search(core)
    d = len(m.group(1)) if m else 0
    return 0.5 * (10 ** -d) * (0.01 if pct else 1.0)


@dataclass
class Verdict:
    ok: bool
    unmatched: list[str] = field(default_factory=list)
    derivations: list[str] = field(default_factory=list)   # 审计：放行的派生组合式
    reasons: list[str] = field(default_factory=list)


class AnswerValidator:
    """答案中每个数字都必须 ∈ 可信集，或是可信值的算术组合（派生链）。"""

    def __init__(self, eps: float = EPS, max_combo: int = 3) -> None:
        self.eps = eps
        self.max_combo = max_combo

    def close(self, a: float, b: float) -> bool:
        return abs(a - b) <= self.eps * max(1.0, abs(b))

    def validate(self, answer_text: str, trusted: dict[str, float]) -> Verdict:
        vals = list(trusted.values())
        verdict = Verdict(ok=True)
        for m in iter_number_matches(answer_text):
            tok = m.group(0)
            if is_year_context(tok, answer_text, m.end()):
                continue                  # 年份时间状语不参与数值校验
            cands = candidate_values(tok)
            slack = rounding_slack(tok)   # 显示精度舍入容差（诚实舍入≠幻觉）
            if any(abs(c - v) <= self.eps * max(1.0, abs(v)) + slack
                   for c in cands for v in vals):
                continue
            hit = self._derive(cands, vals)
            if hit is not None:
                verdict.derivations.append(f"{tok} = {hit}")
                continue
            verdict.ok = False
            verdict.unmatched.append(tok)
        if not verdict.ok:
            verdict.reasons.append(
                f"{len(verdict.unmatched)} 个数字不在可信集合及其派生闭包内"
            )
        return verdict

    def _derive(self, cands: list[float], vals: list[float]) -> str | None:
        """在 ≤max_combo 个可信值的四则组合里找匹配（含百分比换算）。

        §9.2-2 性能重构：由 O(n³) 组合枚举改为「目标反演」——加减与乘可解出
        另一操作数的精确容差区间（expr−c 恰为 ±(b−b*)，偏差不随量级放大），
        二分定位；三值和降为 O(n²)·二分；除法经比值区间反解，区间退化
        （目标比 ≈0）时回退线性扫。所有命中一律回到 close() 精确复核，
        窗口只做超集预筛——语义与审计标签格式与旧实现保持一致。
        max_combo > 3 按 3 处理（旧实现对 size ≥ 3 的组合也仅做求和）。
        """
        pool = sorted({v for v in vals if v != 0})
        if not pool or self.max_combo < 1:
            return None
        eps = self.eps

        def in_window(center: float, half: float) -> list[float]:
            lo_i = bisect.bisect_left(pool, center - half)
            hi_i = bisect.bisect_right(pool, center + half)
            return pool[lo_i:hi_i]

        # size 1：单值直查
        for v in pool:
            if any(self.close(c, v) for c in cands):
                return f"{v:g}"

        if self.max_combo >= 2:
            for c in cands:
                w = eps * (1.0 + abs(c)) * 2.0     # 命中操作数的必然超集窗口
                for a in pool:
                    # 加减：|a±b−c| ≤ ε·max(1,|a±b|) ⇔ b 落精确区间
                    for b in in_window(c - a, w):
                        if self.close(c, a + b):
                            return f"{a:g}+{b:g}"
                    for b in in_window(a - c, w):
                        if self.close(c, a - b):
                            return f"{a:g}-{b:g}"
                    for b in in_window(a + c, w):
                        if self.close(c, b - a):
                            return f"{b:g}-{a:g}"
                    # 乘：ab−c = a(b−c/a)，区间半宽 w/|a|；|a| 过小时回退线性扫
                    if abs(a) > 2 * eps:
                        for b in in_window(c / a, w / abs(a)):
                            if self.close(c, a * b):
                                return f"{a:g}*{b:g}"
                    else:
                        for b in pool:
                            if self.close(c, a * b):
                                return f"{a:g}*{b:g}"
                    # 除 a/b=c：比值 x 必落 [c−w, c+w]（引理见 docstring），反解 b
                    # 的区间端点；区间跨 0（目标比≈0）时回退线性扫。
                    # 除 b/a=c：b=a·x 是线性映射，区间直接精确可得。
                    lo_x, hi_x = c - w, c + w
                    if lo_x <= 0 <= hi_x:
                        for b in pool:
                            if self.close(c, a / b):
                                return f"{a:g}/{b:g}"
                    else:
                        e1, e2 = a / lo_x, a / hi_x
                        mid, half = (e1 + e2) / 2, abs(e1 - e2) / 2 + 1e-9
                        for b in in_window(mid, half):
                            if self.close(c, a / b):
                                return f"{a:g}/{b:g}"
                    for b in in_window(a * c, w * abs(a)):
                        if self.close(c, b / a):
                            return f"{b:g}/{a:g}"

        if self.max_combo >= 3:
            # 三值和：固定两值后第三值的区间仍是精确的（和差同规则）
            for c in cands:
                w = eps * (1.0 + abs(c)) * 2.0
                for i, a in enumerate(pool):
                    for b in pool[i:]:
                        partial = a + b
                        for d in in_window(c - partial, w):
                            if self.close(c, partial + d):
                                return f"{a:g}+{b:g}+{d:g}"

        # 百分比语义：n ≈ a/b*100（等价于比值命中 c/100）
        for c in cands:
            cp = c / 100.0
            w = eps * (max(1.0, abs(cp)) + max(1.0, abs(c))) * 2.0 / 100.0
            for a in pool:
                lo_x, hi_x = cp - w, cp + w
                if lo_x <= 0 <= hi_x:
                    for b in pool:
                        if self.close(c, a / b * 100):
                            return f"({a:g}/{b:g})*100"
                else:
                    e1, e2 = a / lo_x, a / hi_x
                    for b in in_window((e1 + e2) / 2, abs(e1 - e2) / 2 + 1e-9):
                        if self.close(c, a / b * 100):
                            return f"({a:g}/{b:g})*100"
        return None
