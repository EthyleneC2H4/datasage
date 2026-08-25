"""★ 幻觉数值校验器 —— grounded answers 的守门人（提案 §4.1 规约的落地）。

三条边界：
1. 可信源边界：只信 execute_result 绑定的变量（kernel_capture.TrustedValues）；
2. 归一化协议：千分位/货币符号/百分号剥离 + 相对容差 ε=1e-6（浮点求和顺序差异）；
3. 派生链追溯：最终值可追溯为若干可信值的算术组合时放行，组合式记入审计日志。

校验器自身可靠性由 calibration 模块的 50 例标定集量化（误报率/漏报率）。
"""

from __future__ import annotations

import itertools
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
        """在 ≤max_combo 个可信值的四则组合里找匹配（含百分比换算）。"""
        pool = [v for v in vals if v != 0]
        for size in range(1, self.max_combo + 1):
            for combo in itertools.combinations_with_replacement(pool, size):
                exprs = self._combo_exprs(combo)
                for label, value in exprs:
                    if any(self.close(c, value) for c in cands):
                        return label
        # 百分比语义：n ≈ a/b*100
        for a in pool:
            for b in pool:
                if b != 0 and any(self.close(c, a / b * 100) for c in cands):
                    return f"({a:g}/{b:g})*100"
        return None

    def _combo_exprs(self, combo: tuple[float, ...]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        labels = "+".join(f"{v:g}" for v in combo)
        out.append((labels, sum(combo)))
        if len(combo) == 2:
            a, b = combo
            out.append((f"{a:g}*{b:g}", a * b))
            # 减/除是对称枚举：组合按字典序生成，正差值可能只出现在反方向
            out.append((f"{a:g}-{b:g}", a - b))
            out.append((f"{b:g}-{a:g}", b - a))
            out.append((f"{a:g}/{b:g}", a / b if b != 0 else float("inf")))
            out.append((f"{b:g}/{a:g}", b / a if a != 0 else float("inf")))
        return out
