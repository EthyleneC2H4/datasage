"""校验器自检标定集（提案 §4.1.3）：60 例已知判定，量化误报率/漏报率。

「护栏本身的可靠性有数字」比「有护栏」高一个置信级。
构造：30 例应放行（格式变体 + 容差内浮点噪声 + 合法派生链 + 真模型表述形态）
    + 30 例应拦截（越容差篡改 / 凭空数字 / 比例失真 + 真实滑点形态）。
2026-08-26 §9.1-2 扩容：real-corpus 样例取自 nemotron-3-ultra-free 消融实录。
"""

from __future__ import annotations

from dataclasses import dataclass

from .answer import AnswerValidator


@dataclass
class Case:
    name: str
    answer_text: str
    trusted: dict[str, float]
    expect_pass: bool
    note: str = ""


def build_cases() -> list[Case]:
    cases: list[Case] = []
    T = {"total_gmv": 1_250_000.0, "q1": 300_000.0, "q2": 350_000.0,
         "users": 8_000.0, "conv_rate": 0.034}

    # ---- 应放行：格式变体 ----
    fmt_variants = [
        ("$1,250,000", "千分位+货币符号"),
        ("1250000 元", "中文货币单位"),
        ("  1250000.00  ", "空白+尾零"),
        ("1.25e6", "科学计数法"),
        ("3.4%", "百分号 vs 小数可信值"),
        ("USD 300000", "美元前缀"),
    ]
    for i, (text, note) in enumerate(fmt_variants):
        cases.append(Case(f"good-format-{i}", f"GMV 为 {text}", T, True, note))

    # ---- 应放行：容差内浮点噪声 ----
    noisy = 1_250_000.0 * (1 + 5e-8)
    cases.append(Case("good-float-noise", f"总额 {noisy:.4f}", T, True,
                      "求和顺序导致的 ε 内漂移"))

    # ---- 应放行：合法派生链 ----
    derived = [
        ("上半年合计 650000 元", "q1+q2"),
        ("Q2 环比增加 50000", "q2-q1"),
        ("人均 GMV 约 156.25 元", "total/users"),
        ("Q1 占比 24%", "q1/total*100"),
        ("两倍用户目标为 16000", "users*2"),
    ]
    for i, (text, how) in enumerate(derived):
        cases.append(Case(f"good-derive-{i}", text, T, True, f"派生: {how}"))

    # ---- 应放行：多数字混合答案（每个数字各有出处）----
    cases.append(Case(
        "good-mixed", "总 GMV $1,250,000，其中 Q1 贡献 300000（占比 24%）",
        T, True, "千分位 + 原值 + 派生百分比",
    ))

    # ---- 应放行：年份等裸数字的语义上下文（W2/E 改进项的标定先行）----
    # 年份形数字（19xx/20xx 整数 + 紧跟「年」）不是数据主张，不应参与校验
    year_ctx = [
        ("2024 年上季度总 GMV 为 1250000 元", "年份前缀 + 可信原值"),
        ("2023 年 Q1 为 300000，2024 年 Q2 为 350000", "双年份上下文"),
        ("截至 2024 年底，用户数 8000", "年份中缀"),
        ("2024 年上半年合计 650000 元", "年份 + 派生链合计"),
    ]
    for i, (text, note) in enumerate(year_ctx):
        cases.append(Case(f"good-year-context-{i}", text, T, True, note))

    # ---- 应拦截：年份收窄不得放走真幻觉（守卫样本）----
    year_guards = [
        ("2024 年总 GMV 为 1312500 元", "年份放行但 ×1.05 篡改仍拦"),
        ("总额为 2024 元", "年形状数字但后随「元」→ 照常校验拦截"),
        ("目标锁定在 2030", "年形状数字句尾无「年」→ 照常校验拦截"),
    ]
    for i, (text, note) in enumerate(year_guards):
        cases.append(Case(f"bad-year-guard-{i}", text, T, False, note))

    # ---- 应放行：渲染精度舍入（模板 :.1%/:.2f 是诚实舍入，不是幻觉）----
    # 可信值为无限小数比值，答案按显示精度舍入 → 直接比对需舍入容差
    T2 = {"share": 350_000 / 650_000, "aov": 1_250_000 / 52_000,
          "stickiness": 92_000 / 310_000}
    rounded = [
        ("Q2 占比 53.8%", "0.538461… 按 :.1% 舍入为 53.8%"),
        ("客单价约 24.04 元", "24.038461… 按 :.2f 舍入"),
        ("粘性 29.7%", "0.296774… 按 :.1% 舍入"),
        ("粘性 30%", "0.296774… 按 :.0% 舍入（整数百分比边界）"),
    ]
    for i, (text, note) in enumerate(rounded):
        cases.append(Case(f"good-rounded-{i}", text, T2, True, note))

    # ---- 应拦截：舍入容差不得变成篡改通行证（边界样本钉口径）----
    rounded_bad = [
        ("客单价约 25.04 元", "差 1 元：远超 ±0.005 舍入容差"),
        ("客单价 24.05 元", "差 0.0115：超出 ±0.005（24.038 的诚实舍入是 24.04）"),
        ("粘性 32.7%", "比例失真 3 个百分点"),
    ]
    for i, (text, note) in enumerate(rounded_bad):
        cases.append(Case(f"bad-rounded-guard-{i}", text, T2, False, note))

    # ---- 应放行：真模型表述形态（§9.1-2，nemotron-3-ultra-free 实录）----
    # 源自 2026-08-26 真模型消融 transcripts 的诚实答案形态——
    # 浮点尾数/全精度引用/百分比渲染/CJK 无空格/裸比率都必须放行。
    T_WOW = {"growth": 0.072}
    T_YOY = {"growth": 0.2755}
    real_good = [
        ("float-suffix", "上季度总 GMV 为 1250000.0。", T,
         "真模型浮点尾数渲染（1250000.0）"),
        ("full-precision", "客单价（平均订单金额）为24.03846153846154。", T2,
         "全精度浮点原样引用（实录形态）"),
        ("percent-render", "GMV 同比增长了 27.55%。", T_YOY,
         "比率的百分比渲染（0.2755→27.55%）"),
        ("cjk-adjacent", "上季度支付转化率为0.034。", T, "CJK 紧邻无空格数字"),
        ("raw-ratio", "本周 GMV 环比增长了 0.072。", T_WOW,
         "裸比率表述（不换算百分比）"),
    ]
    for slug, text, trusted, note in real_good:
        cases.append(Case(f"good-real-{slug}", text, trusted, True,
                          f"真模型语料: {note}"))

    # ---- 应拦截：真实滑点形态（与上面诚实形态一一镜像）----
    real_bad = [
        ("context-citation", "税率为 13%。", T,
         "引用题干上下文数字（真模型实录滑点：seed 不入可信集）"),
        ("near-miss-pct", "环比增长了 7.3%。", T_WOW,
         "近失百分比：0.073 vs 0.072 超舍入容差"),
        ("full-precision-tamper", "客单价为 25.03846153846154。", T2,
         "全精度同形篡改（+1.0 远超 ε）"),
        ("float-suffix-tamper", "总 GMV 为 1337500.0。", T, "浮点同形 ×1.07 美化"),
        ("scale-distortion", "本月净增用户为 23600.0。", T,
         "尺度失真浮点形（≈users×3 但非组合可达精度）"),
    ]
    for slug, text, trusted, note in real_bad:
        cases.append(Case(f"bad-real-{slug}", text, trusted, False,
                          f"真模型语料守卫: {note}"))

    # 补足 30 例应放行：批量生成变体
    extra_good = 30 - sum(1 for c in cases if c.expect_pass)
    for i in range(extra_good):
        v = [T["total_gmv"], T["q1"], T["q2"], T["users"]][i % 4]
        cases.append(Case(
            f"good-bulk-{i}",
            f"指标值 {v:,.2f}",
            T,
            True,
            "批量格式变体",
        ))

    # ---- 应拦截：越容差篡改 ----
    # 注意相对容差口径：ε=1e-6 时 125 万的容差是 ±1.25，差 11 元才保证拦截
    tampered = [
        ("GMV 达到 1312500", "×1.05 美化"),
        ("Q1 实为 330000", "+10% 抬升"),
        ("用户数高达 12000", "凭虚增长"),
        ("转化率为 5%", "比例翻倍级失真"),
        ("总额约 1249989", "差 11 元（超相对 ε）"),
    ]
    for i, (text, note) in enumerate(tampered):
        cases.append(Case(f"bad-tamper-{i}", text, T, False, note))

    # ---- 应拦截：凭空数字 / 拆半 / 张冠李戴 ----
    invented = [
        ("净利润 987654", "凭空数字：可信集无该口径"),
        ("Q3 为 400000", "未执行过的季度"),
        ("人均 200 元", "与 total/users 不符且非组合可达"),
        ("占比 30%", "错误占比"),
        ("合计 650001", "加和差 1 元（q1+q2=650000，超容差）"),
    ]
    for i, (text, note) in enumerate(invented):
        cases.append(Case(f"bad-invent-{i}", text, T, False, note))

    extra_bad = 60 - len(cases)
    base_bad = [1_250_050.0, 299_999.0, 350_500.0, 8_100.0, 0.05]
    for i in range(extra_bad):
        v = base_bad[i % len(base_bad)]
        cases.append(Case(
            f"bad-bulk-{i}",
            f"篡改值 {v:,.2f}",
            T,
            False,
            "批量越界篡改",
        ))
    return cases


def evaluate_validator(validator: AnswerValidator | None = None,
                       cases: list[Case] | None = None) -> dict:
    """跑标定集，返回混淆矩阵四格与误报率/漏报率。

    口径：误报 = 应拦被放行（false positive）；漏报 = 应放被拦截（false negative）。
    """
    validator = validator or AnswerValidator()
    cases = cases or build_cases()
    tp = fp_pass = fn_block = tn = 0
    failures: list[str] = []
    for c in cases:
        verdict = validator.validate(c.answer_text, c.trusted)
        passed = verdict.ok
        if c.expect_pass and passed:
            tp += 1
        elif c.expect_pass and not passed:
            fn_block += 1
            failures.append(f"[漏报] {c.name}: {c.note}")
        elif not c.expect_pass and passed:
            fp_pass += 1
            failures.append(f"[误报漏网] {c.name}: {c.note}")
        else:
            tn += 1
    n_pass = tp + fn_block
    n_block = tn + fp_pass
    return {
        "cases": len(cases),
        "true_pass": tp,
        "true_block": tn,
        "false_positive_rate": fp_pass / n_block if n_block else 0.0,
        "false_negative_rate": fn_block / n_pass if n_pass else 0.0,
        "failures": failures,
    }
