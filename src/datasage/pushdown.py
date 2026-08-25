"""DuckDB 聚合下推实装（Phase D）：route 判定 duckdb 后真正走 SQL 下推。

设计立场：
- **机械翻译而非 NL→SQL**：SQL 从画像 schema + 结构化 agg 规格生成（列名来自
  TableProfile，未知列直接 ValueError）——本项目做的是「答案守门」，不做
  开放域 Text2SQL（ROADMAP §5 明确不做）。
- **结果仍走 TrustedValues 协议**：SQL 查询结果以 execute_result 等价物
  （Msg("execute_result", {variable: 别名, value})）登记进可信集——下游校验器
  对「内核算的数」与「下推查的数」一视同仁，可信源边界不因引擎而松动。
- 大文件路径与小文件路径在同一测试套件下确定性可测：合成文件行数参数化，
  阈值参数化（小合成文件也能触发 duckdb route）。
依赖为 optional extra：datasage[pushdown]（duckdb）；pandas 仅 dev group
（基准对照组用，运行时不依赖）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .kernel_capture import Msg, TrustedValues
from .profiler import TableProfile

AGG_FUNCS = ("sum", "count", "avg", "min", "max")
KIND_TO_DUCKDB = {"int": "BIGINT", "float": "DOUBLE", "str": "VARCHAR", "empty": "VARCHAR"}


@dataclass
class AggSpec:
    """结构化聚合规格：(函数, 列)。col 允许三种形态：

    - '*'（仅 count）；- 单个画像列名；- 画像列上的算术表达式（如 qty*price）。
    表达式内的标识符逐一对照画像 schema 校验，引号/分号等一律拒绝——
    机械翻译层的白名单，不是开放域 NL→SQL。
    """

    func: str
    col: str

    def sql(self) -> str:
        if self.func == "count" and self.col == "*":
            return "count(*)"
        return f"{self.func}({self.col})"


def _expr_idents(expr: str) -> list[str]:
    import re

    if any(ch in expr for ch in "\"';"):
        raise ValueError(f"聚合表达式含非法字符: {expr}")
    return re.compile(r"[A-Za-z_]\w*").findall(expr)


def _validate_agg(a: AggSpec, known: set[str]) -> None:
    if a.func not in AGG_FUNCS:
        raise ValueError(f"不允许的聚合函数: {a.func}")
    if a.col == "*":
        if a.func != "count":
            raise ValueError("'*' 仅允许 count")
        return
    if a.col in known:
        return
    idents = _expr_idents(a.col)
    unknown = [i for i in idents if i not in known]
    if unknown:
        raise ValueError(f"聚合列不在画像 schema: {unknown}（{a.col}）")


def typed_read_csv_spec(profile: TableProfile) -> str:
    """从画像 schema 机械翻译出带类型的 read_csv 列说明（跳过嗅探，确定性）。"""
    cols = ", ".join(
        f"'{c.name}': '{KIND_TO_DUCKDB[c.kind]}'" for c in profile.columns
    )
    return f"read_csv('{profile.path}', header=true, columns={{{cols}}})"


def build_pushdown_sql(profile: TableProfile,
                       group_by: str | None = None,
                       aggs: list[AggSpec] | None = None,
                       table_alias: str = "t") -> str:
    """从画像 schema 机械翻译出列裁剪 + 聚合下推 SQL。

    未知列 / 非法聚合函数 → ValueError（生成层拒绝，而不是让 SQL 层报错）。
    """
    known = {c.name for c in profile.columns}
    aggs = aggs or []
    sel_cols: list[str] = []
    if group_by is not None:
        if group_by not in known:
            raise ValueError(f"group_by 列不在画像 schema: {group_by}")
        sel_cols.append(group_by)
    select_parts = list(sel_cols)
    for a in aggs:
        _validate_agg(a, known)
        select_parts.append(a.sql())
    if not select_parts:
        raise ValueError("至少需要 group_by 或一个聚合")
    aliased = [f'"{table_alias}"."{c}"' if i < len(sel_cols) else c
               for i, c in enumerate(select_parts)]
    aliases = ([f'"{group_by}"'] if group_by else []) + \
              [f'"agg_{i}"' for i in range(len(aggs))]
    cols_sql = ", ".join(f"{e} AS {a}" for e, a in zip(aliased, aliases))
    group_cols = ", ".join(f'"{c}"' for c in sel_cols)
    sql = (f"SELECT {cols_sql} FROM {typed_read_csv_spec(profile)} "
           f'AS "{table_alias}"')
    if group_by:
        sql += f" GROUP BY {group_cols}"
        sql += f' ORDER BY "{group_by}"'
    return sql


def run_pushdown(sql: str, *, con=None) -> list[Msg]:
    """执行下推 SQL，结果按 execute_result 等价物返回（调用方登记进 TrustedValues）。"""
    import duckdb

    own = con is None
    conn = con or duckdb.connect()
    try:
        rel = conn.execute(sql)
        names = [d[0] for d in rel.description]
        rows = rel.fetchall()
    finally:
        if own:
            conn.close()
    msgs: list[Msg] = []
    if len(rows) == 1:                       # 标量聚合 → 单变量绑定（与内核口径一致）
        for name, val in zip(names, rows[0]):
            msgs.append(Msg("execute_result", {"variable": name, "value": float(val)}))
    else:                                    # 分组聚合 → 每组变量别名 agg_{col}_{key}
        gi, agg_idx = 0, []
        for i, n in enumerate(names):
            if n.startswith("agg_"):
                agg_idx.append(i)
        for row in rows:
            key = str(row[gi]).replace("-", "_").replace(".", "_")
            for j in agg_idx:
                msgs.append(Msg("execute_result",
                                {"variable": f"{names[j]}_{key}", "value": float(row[j])}))
    return msgs


def pushdown_to_trusted(sql: str, *, con=None) -> TrustedValues:
    """便捷封装：下推结果登记进独立 TrustedValues（协议复用演示）。"""
    tv = TrustedValues()
    tv.register_from(run_pushdown(sql, con=con))
    return tv


# ---- 基准对照（pandas 全量 vs duckdb 下推） ----------------------------------

def pandas_baseline(path: str | Path, group_by: str,
                    value_expr_cols: tuple[str, str, str]) -> dict[str, float]:
    """同口径 pandas 全量加载基线：(qty_col, price_col, discount_col) 净额分组求和。

    变量别名与下推路径一致（agg_0_{组键}）：同一计算在两个引擎产出同名变量，
    便于逐值对账与可信集交叉核验。
    """
    import pandas as pd

    df = pd.read_csv(path)
    q, p, d = value_expr_cols
    df["_net"] = df[q] * df[p] * (1 - df[d])
    s = df.groupby(group_by, sort=True)["_net"].sum()
    return {f"agg_0_{str(k).replace('.', '_')}": float(v) for k, v in s.items()}
