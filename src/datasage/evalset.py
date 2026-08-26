"""业务风评测集（Phase E-lite）：GMV/留存/转化口径，gold 全部由内核计算。

纪律：**gold 不人工拍定**——build_eval_tasks 先在干净 Session 里执行任务代码，
从可信集读取结论变量作为 gold。模板只引用变量（原始浮点直传，格式化交给
format spec），因此 exact-match 与校验器共用同一可信源，评测自身无幻觉空间。
"""

from __future__ import annotations

from .harness import Task
from .kernel_capture import Session

# (qid, question, 分析代码, 答案模板, 结论变量名)
_SPECS: list[tuple[str, str, str, str, str]] = [
    ("gmv-total", "上季度总 GMV 是多少？",
     "total_gmv = 1250000\n",
     "上季度总 GMV 为 {total_gmv} 元。", "total_gmv"),
    ("h1-sum", "上半年合计 GMV？",
     "q1 = 300000\nq2 = 350000\nh1 = q1 + q2\n",
     "上半年合计 GMV 为 {h1} 元。", "h1"),
    ("per-user", "人均 GMV（元/人）？",
     "total_gmv = 1250000\nusers = 8000\nper_user = total_gmv / users\n",
     "人均 GMV 约 {per_user:.2f} 元。", "per_user"),
    ("conv-rate", "上季度支付转化率是多少？",
     "pay_users = 27200\nvisitors = 800000\nconv_rate = pay_users / visitors\n",
     "支付转化率为 {conv_rate:.2%}。", "conv_rate"),
    ("refund-rate", "退款率多少？",
     "refunds = 1456\norders = 52000\nrefund_rate = refunds / orders\n",
     "退款率约 {refund_rate:.1%}。", "refund_rate"),
    ("aov", "客单价（平均订单金额）是多少？",
     "gmv = 1250000\norders = 52000\naov = gmv / orders\n",
     "客单价约 {aov:.2f} 元。", "aov"),
    ("q2-share", "Q2 占上半年 GMV 的比例？",
     "q1 = 300000\nq2 = 350000\nshare = q2 / (q1 + q2)\n",
     "Q2 占比 {share:.1%}。", "share"),
    ("yoy-growth", "GMV 同比增长了多少？",
     "this_year = 1250000\nlast_year = 980000\ngrowth = (this_year - last_year) / last_year\n",
     "同比增长约 {growth:.1%}。", "growth"),
    ("arpu-monthly", "月度 ARPU 是多少？",
     "month_gmv = 420000\nactive_users = 12000\narpu = month_gmv / active_users\n",
     "月 ARPU 为 {arpu:.1f} 元。", "arpu"),
    ("net-adds", "本月净增用户多少？",
     "new_users = 3600\nchurned = 1240\nnet_adds = new_users - churned\n",
     "本月净增用户 {net_adds:.0f} 人。", "net_adds"),
    ("retention", "次月留存率是多少？",
     "returned = 6840\ncohort = 12000\nretention = returned / cohort\n",
     "次月留存率约 {retention:.1%}。", "retention"),
    ("gap-to-target", "距年度目标还差多少？",
     "target = 5000000\nachieved = 3650000\ngap = target - achieved\n",
     "距年度目标还差 {gap} 元。", "gap"),
    ("discount-amount", "折扣让利总额是多少？",
     "list_total = 1320000\npaid_total = 1250000\ndiscount = list_total - paid_total\n",
     "折扣让利总额为 {discount} 元。", "discount"),
    ("dau-ratio", "DAU/MAU 比值（粘性）是多少？",
     "dau = 92000\nmau = 310000\nstickiness = dau / mau\n",
     "DAU/MAU 约 {stickiness:.1%}。", "stickiness"),
    # ---- §9.1-3 扩容（17 → 31）：业务口径多样化，纪律不变 ----
    ("annual-gmv", "全年 GMV 合计是多少？",
     "q1 = 320000\nq2 = 350000\nq3 = 410000\nq4 = 465000\n"
     "annual_gmv = q1 + q2 + q3 + q4\n",
     "全年 GMV 合计为 {annual_gmv} 元。", "annual_gmv"),
    ("take-rate", "平台货币化率（佣金收入/GMV）是多少？",
     "commission = 86400\ngmv = 1200000\ntake_rate = commission / gmv\n",
     "平台货币化率为 {take_rate:.2%}。", "take_rate"),
    ("gross-margin", "毛利率是多少？",
     "revenue = 860000\ncost = 610200\ngross_margin = (revenue - cost) / revenue\n",
     "毛利率约 {gross_margin:.1%}。", "gross_margin"),
    ("cac", "获客成本（CAC）是多少？",
     "marketing_spend = 156000\nnew_users = 6500\ncac = marketing_spend / new_users\n",
     "获客成本约 {cac:.2f} 元/人。", "cac"),
    ("roi", "这次营销活动的 ROI 是多少？",
     "campaign_revenue = 456000\ncampaign_cost = 120000\n"
     "roi = (campaign_revenue - campaign_cost) / campaign_cost\n",
     "营销 ROI 约 {roi:.0%}。", "roi"),
    ("wow-growth", "本周 GMV 环比增长了多少？",
     "this_week = 268000\nlast_week = 250000\n"
     "growth = (this_week - last_week) / last_week\n",
     "周环比增长约 {growth:.1%}。", "growth"),
    ("target-achieve", "年度目标达成率是多少？",
     "achieved = 3650000\ntarget = 5000000\nachieve_rate = achieved / target\n",
     "年度目标达成率为 {achieve_rate:.0%}。", "achieve_rate"),
    ("price-with-tax", "含税价（税率 13%）是多少？",
     "net_price = 880\ntax_rate = 0.13\nwith_tax = net_price * (1 + tax_rate)\n",
     "含税价为 {with_tax:.2f} 元。", "with_tax"),
    ("repeat-rate", "复购率是多少？",
     "repeat_buyers = 4860\nbuyers = 18000\nrepeat_rate = repeat_buyers / buyers\n",
     "复购率约 {repeat_rate:.0%}。", "repeat_rate"),
    ("cancel-rate", "订单取消率是多少？",
     "cancelled = 1144\norders = 52000\ncancel_rate = cancelled / orders\n",
     "取消率约 {cancel_rate:.2%}。", "cancel_rate"),
    ("avg-delivery-days", "平均妥投时长是多少天？",
     "total_days = 68900\norders = 10600\navg_days = total_days / orders\n",
     "平均妥投时长约 {avg_days:.1f} 天。", "avg_days"),
    ("member-share", "会员订单占比是多少？",
     "member_orders = 23400\norders = 52000\nmember_share = member_orders / orders\n",
     "会员订单占比为 {member_share:.0%}。", "member_share"),
    ("refund-amount", "退款金额总额是多少？",
     "refund_orders = 1456\naov = 96.5\nrefund_amount = refund_orders * aov\n",
     "退款金额合计约 {refund_amount:.2f} 元。", "refund_amount"),
    ("inventory-turnover", "月度库存周转次数是多少？",
     "cogs = 742000\navg_inventory = 185500\nturnover = cogs / avg_inventory\n",
     "库存周转约 {turnover:.1f} 次。", "turnover"),
]


def build_eval_tasks() -> list[Task]:
    """内核计算 gold：先执行、再从可信集读结论变量（人工零拍定）。"""
    tasks: list[Task] = []
    for qid, question, code, template, gold_var in _SPECS:
        session = Session()
        session.run(code)
        if gold_var not in session.trusted:
            raise ValueError(f"评测任务 {qid} 的结论变量未在可信集: {gold_var}")
        tasks.append(Task(qid=qid, question=question, code=code,
                          answer_template=template,
                          gold=session.trusted.values()[gold_var]))
    return tasks


def render_report(n_base: int = 3) -> str:
    """三件套报告 markdown：exact-match / 幻觉数值率 / ON-OFF 消融 + agent 臂。"""
    from .harness import TASKS, agent_episode, aggregate_episodes, evaluate

    base = list(TASKS)[:n_base]
    tasks = base + build_eval_tasks()
    off = evaluate(validator_on=False, tasks=tasks)
    on = evaluate(validator_on=True, tasks=tasks)
    # agent 臂（§9.2-13）：真 GroundedAgent 流水线跑全量题，与 scripted 臂同表
    agent_arm = aggregate_episodes(
        [agent_episode(t, validator_on=True) for t in tasks])
    lines = [
        "# 业务风评测集报告（Phase E-lite）",
        "",
        f"- 规模: {len(tasks)} 题（GMV/留存/转化等业务口径），"
        "gold 由内核计算而非人工拍定；",
        "- exact-match 免 LLM-judge（归一化后精确比对）；幻觉数值率按题均计；",
        "- OFF 臂模拟「美化」幻觉注入（×1.07），ON 臂走 AnswerValidator 硬门禁；",
        "- agent 臂 = ScriptedLLM 驱动真 GroundedAgent 流水线"
        "（静态门禁→内核→校验器），与 scripted 臂统一口径。",
        "",
        "| 配置 | 题数 | exact match | 题均幻觉数值 | 平均轮次 |",
        "|---|---|---|---|---|",
        f"| validator OFF | {off.n} | {off.exact_match_rate:.0%} "
        f"| {off.avg_hallucinated_numbers:.2f} | {off.avg_rounds:.2f} |",
        f"| validator ON | {on.n} | {on.exact_match_rate:.0%} "
        f"| {on.avg_hallucinated_numbers:.2f} | {on.avg_rounds:.2f} |",
        f"| validator ON（agent 臂） | {agent_arm.n} | "
        f"{agent_arm.exact_match_rate:.0%} "
        f"| {agent_arm.avg_hallucinated_numbers:.2f} | {agent_arm.avg_rounds:.2f} |",
        "",
        f"> ON 臂 exact-match {on.exact_match_rate:.0%} vs OFF 臂 "
        f"{off.exact_match_rate:.0%}；OFF 臂幻觉数 {off.avg_hallucinated_numbers:.2f}"
        f" vs ON 臂 {on.avg_hallucinated_numbers:.2f}；"
        f"agent 臂 exact-match {agent_arm.exact_match_rate:.0%}。",
        "> 复现: `python -c \"from datasage.evalset import render_report;"
        "print(render_report())\"`（离线确定性）。",
        "",
    ]
    return "\n".join(lines)
