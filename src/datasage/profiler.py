"""数据画像与路由（提案 data_router/ mini 版）：stdlib csv，零重依赖。

首步自动画像注入上下文：schema/基数/缺失率/采样 head——agent 看到的永远是
「摘要 + 采样」，原始行数据不进 prompt（威胁模型边界 a，见 README）。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

DUCKDB_THRESHOLD_MB = 100.0     # >100MB 切列式 SQL 下推路径
AVG_ROW_BYTES = 120             # 行宽估算（画像后可用真实均值替换）


@dataclass
class ColumnProfile:
    name: str
    kind: str                 # int / float / str / empty
    cardinality: int
    missing_rate: float


@dataclass
class TableProfile:
    path: str
    rows: int
    columns: list[ColumnProfile] = field(default_factory=list)
    head: list[dict[str, str]] = field(default_factory=list)

    def summary_for_prompt(self) -> str:
        """进 prompt 的画像摘要（原始数据不出本机边界的落地）。"""
        lines = [f"table: {Path(self.path).name}  rows={self.rows}"]
        for c in self.columns:
            lines.append(
                f"- {c.name} [{c.kind}] distinct={c.cardinality} "
                f"missing={c.missing_rate:.1%}"
            )
        if self.head:
            lines.append("sample_head:")
            for row in self.head:
                lines.append("  " + ", ".join(f"{k}={v}" for k, v in row.items()))
        return "\n".join(lines)


def _infer_kind(values: list[str]) -> str:
    vals = [v for v in values if v != ""]
    if not vals:
        return "empty"
    try:
        [float(v) for v in vals]
        all_int = all("." not in v and "e" not in v.lower() for v in vals)
        return "int" if all_int else "float"
    except ValueError:
        return "str"


def profile_csv(path: str | Path, sample_rows: int = 3) -> TableProfile:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        cols: dict[str, list[str]] = {name: [] for name in (reader.fieldnames or [])}
        rows = 0
        head: list[dict[str, str]] = []
        for row in reader:
            rows += 1
            for k, v in row.items():
                cols[k].append(v)
            if len(head) < sample_rows:
                head.append(dict(row))
    profiles = []
    n = max(1, rows)
    for name, values in cols.items():
        missing = sum(1 for v in values if v == "")
        profiles.append(ColumnProfile(
            name=name,
            kind=_infer_kind(values),
            cardinality=len({v for v in values if v != ""}),
            missing_rate=missing / n,
        ))
    return TableProfile(path=str(path), rows=rows, columns=profiles, head=head)


@dataclass
class RouteDecision:
    engine: str            # duckdb / pandas
    reason: str
    est_size_mb: float


def route(profile: TableProfile,
          threshold_mb: float = DUCKDB_THRESHOLD_MB) -> RouteDecision:
    """大文件路由：>阈值 → DuckDB 谓词/聚合下推；否则 pandas 全量加载。"""
    est_mb = profile.rows * AVG_ROW_BYTES * max(1, len(profile.columns)) / 1e6
    # 更诚实的行宽估算：按采样行实际字符宽度放大（UTF-8 CJK ×3 上界）
    if profile.head:
        width = max(sum(len(str(v)) for v in row.values()) for row in profile.head)
        est_mb = profile.rows * width * 2 / 1e6
    if est_mb > threshold_mb:
        return RouteDecision("duckdb", f"估算 {est_mb:.1f}MB > {threshold_mb}MB 阈值",
                             est_mb)
    return RouteDecision("pandas", f"估算 {est_mb:.1f}MB ≤ {threshold_mb}MB", est_mb)
