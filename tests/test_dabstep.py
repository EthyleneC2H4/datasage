"""DABstep 接入层离线测试：模式表 / pandas 后端可信集契约 / 归一化评分。

不依赖真实下载数据——合成迷你 payments 帧镜像官方 schema。
"""

import pytest

from datasage.answer import AnswerValidator
from datasage.dabstep import (
    EpisodeResult,
    PandasBackend,
    dab_exact_match,
    render_report,
    run_episode,
    solve,
)
from datasage.harness import Task as _UnusedTask  # noqa: F401  确认 harness 可共存


def _mini_csv(tmp_path):
    """合成 payments.csv：BE 是 fraud 最多的 ip_country；NL 是 issuing 众数。"""
    rows = [
        # psp_reference, merchant, card_scheme, year, hour_of_day, minute_of_hour,
        # day_of_year, is_credit, eur_amount, ip_country, issuing_country,
        # device_type, ip_address, email_address, card_number,
        # shopper_interaction, card_bin, has_fraudulent_dispute,
        # is_refused_by_adyen, aci, acquirer_country
        ["1", "M", "GlobalCard", 2023, 1, 0, 1, False, 10.0, "NL", "NL", "Windows",
         "ip", "@e", "card", "Ecommerce", 4802, False, False, "F", "NL"],
        ["2", "M", "GlobalCard", 2023, 2, 0, 2, True, 20.0, "BE", "NL", "macOS",
         "ip", "@e", "card", "Ecommerce", 4802, True, False, "F", "NL"],
        ["3", "M", "GlobalCard", 2023, 3, 0, 3, False, 30.0, "BE", "SE", "Linux",
         "ip", "@e", "card", "Ecommerce", 4802, False, False, "F", "SE"],
    ]
    header = (
        "psp_reference,merchant,card_scheme,year,hour_of_day,minute_of_hour,"
        "day_of_year,is_credit,eur_amount,ip_country,issuing_country,device_type,"
        "ip_address,email_address,card_number,shopper_interaction,card_bin,"
        "has_fraudulent_dispute,is_refused_by_adyen,aci,acquirer_country\n"
    )
    csv = tmp_path / "payments.csv"
    csv.write_text(header + "\n".join(",".join(map(str, r)) for r in rows), encoding="utf-8")
    fees = tmp_path / "fees.json"
    fees.write_text(
        '[{"ID": 1, "card_scheme": "GlobalCard", "account_type": [], "capture_delay": null,'
        ' "monthly_fraud_level": null, "monthly_volume": null,'
        ' "merchant_category_code": [], "is_credit": true, "aci": [],'
        ' "fixed_amount": 0.1, "rate": 19, "intracountry": null}]',
        encoding="utf-8",
    )
    return csv, fees


def _backend(tmp_path):
    csv, fees = _mini_csv(tmp_path)
    return PandasBackend(csv_path=csv, fees_path=fees)


def _task(qid, q, gold=""):
    from datasage.dabstep import DabTask

    return DabTask(task_id=qid, question=q, guidelines="", level="easy", gold=gold)


def test_solver_top_issuing_country(tmp_path):
    res = run_episode(_task("t5", "Which issuing country has the highest number of transactions?",
                            "NL"), _backend(tmp_path))
    assert res.answered and res.correct and res.answer == "NL"


def test_solver_ip_fraud_mc_maps_option_letter(tmp_path):
    q = ("What is the top country (ip_country) for fraud? "
         "A. NL, B. BE, C. ES, D. FR")
    res = run_episode(_task("t49", q, "B. BE"), _backend(tmp_path))
    assert res.answered and res.correct
    assert res.answer == "B. BE"


def test_solver_avg_fee_grounded_in_trusted_set(tmp_path):
    q = ("For credit transactions, what would be the average fee that the card scheme "
         "GlobalCard would charge for a transaction value of 10 EUR?")
    backend = _backend(tmp_path)
    # mini 集只有 1 条 GlobalCard credit 规则：0.1 + 19*10/10000 = 0.119
    res = run_episode(_task("t1273", q, "0.119000"), backend)
    assert res.answered and res.correct
    # 可信集契约：答案数字必须能过校验器（grounded）
    v = AnswerValidator().validate(res.answer, backend.trusted.values())
    assert v.ok and res.hallucinated_numbers == 0
    assert abs(float(res.answer) - 0.119) < 1e-9


def test_unmatched_pattern_counts_as_unanswered(tmp_path):
    res = run_episode(_task("x", "List all fee IDs for account_type = R and aci = B"),
                      _backend(tmp_path))
    assert not res.answered and not res.correct


def test_high_fraud_fine_branches(tmp_path):
    """商户无交易 → rate=0 → Not Applicable；有交易且 ≥7.2% → yes（不迎合 gold）。"""
    q_m = "Is Martinis_Fine_Steakhouse in danger of getting a high-fraud rate fine?"
    res = run_episode(_task("t70", q_m, "Not Applicable"), _backend(tmp_path))
    assert res.answered and res.correct            # mini 集无此商户 → NA 分支

    q_m2 = q_m.replace("Martinis_Fine_Steakhouse", "M")
    res2 = run_episode(_task("t70b", q_m2, gold="Not Applicable"), _backend(tmp_path))
    assert res2.answer == "yes"                    # M: fraud=1/3≈33% ≥7.2%
    assert not res2.correct                        # gold 说 NA 时诚实判错，不迎合


def test_dab_exact_match_protocol():
    assert dab_exact_match("NL", "nl")                       # 大小写无关
    assert dab_exact_match("0.120132", "0.120132")           # 数值精确
    assert dab_exact_match("0.1201320", " 0.120,132 ")       # 千分位+尾零容差
    assert not dab_exact_match("0.121", "0.120132")          # 超 gold 半单位容差
    assert dab_exact_match("1, 2, 5", "5, 2, 1")             # 列表无序
    assert not dab_exact_match("", "42")
    assert dab_exact_match("not applicable", "Not Applicable")


def test_render_report_escapes_and_summarizes():
    results = [
        EpisodeResult("a|b", "easy", "q", "gold|x", answer="ans", answered=True,
                      correct=True),
        EpisodeResult("c", "hard", "q2", "", answered=False),
    ]
    md = render_report(results)
    assert "a\\|b" in md and "gold\\|x" in md                 # 表格不被竖线破坏
    assert "EM(全量) = 50%" in md and "EM(已答) = 100%" in md


def test_solve_dispatch_table_covers_dev_archetypes():
    assert solve("which Issuing Country has the highest number of transactions?") is not None
    assert solve("What is the top country (ip_country) for fraud? A. NL, B. BE, C. ES, D. FR"
                 ) is not None
    assert solve("average fee that the card scheme Foo would charge for a transaction "
                 "value of 10 EUR") is not None
    with pytest.raises(TypeError):
        solve(None)  # type: ignore[arg-type]  模式表假设 question 为 str——钉死契约
