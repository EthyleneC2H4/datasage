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


def count_rows_fast(path: str | Path, chunk_bytes: int = 1 << 20) -> int:
    """二进制块扫换行符数行（不构造任何 Python 字符串对象，130MB ≈ 0.1s）。"""
    with open(path, "rb") as f:
        f.readline()                          # 跳过表头
        n = 0
        while chunk := f.read(chunk_bytes):
            n += chunk.count(b"\n")
    return n


def profile_records(name: str, records: list[dict]) -> TableProfile:
    """内存记录画像（如 cli ask 的 rows）：schema/基数/缺失率/head 全部机械推导。

    存在理由（ROADMAP §9.2-12）：prompt 画像摘要必须来自 profiler 单一来源，
    手写字符串会随数据演化漂移。口径与 profile_csv 一致：值统一 str 化后推断；
    键缺席与 None 同等计缺失（分母恒为记录数）；head 全字符串化，与调用方
    数据无别名。
    """

    def _cell(v: object) -> str:
        return "" if v is None else str(v)

    keys = list(dict.fromkeys(k for rec in records for k in rec))
    matrix = [{k: _cell(rec.get(k)) for k in keys} for rec in records]
    n = max(1, len(records))
    profiles = [
        ColumnProfile(
            name=k,
            kind=_infer_kind([row[k] for row in matrix]),
            cardinality=len({row[k] for row in matrix if row[k] != ""}),
            missing_rate=sum(1 for row in matrix if row[k] == "") / n,
        )
        for k in keys
    ]
    return TableProfile(path=name, rows=len(records), columns=profiles,
                        head=[dict(row) for row in matrix[:3]])


def profile_csv_sampled(path: str | Path, sample_rows: int = 1000,
                        head_rows: int = 3) -> TableProfile:
    """大表采样画像：schema/基数/缺失率基于头部 sample 估计，行数走快速字节扫描。

    与全量 profile_csv 的口径差异（诚实标注）：cardinality 是样本内去重数、
    missing_rate 是样本估计值。存在理由：>100MB 表全量驻留画像本身就会 OOM
    （Phase D 基准实测 500 万行 Python 字符串 ≈ GB 级）——画像不应比数据更贵。
    """
    path = Path(path)
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        cols: dict[str, list[str]] = {name: [] for name in fieldnames}
        head: list[dict[str, str]] = []
        sampled = 0
        for row in reader:
            if sampled >= sample_rows:
                break
            for k, v in row.items():
                cols[k].append(v)
            if len(head) < head_rows:
                head.append(dict(row))
            sampled += 1
    n = max(1, sampled)
    profiles = [
        ColumnProfile(
            name=name,
            kind=_infer_kind(values),
            cardinality=len({v for v in values if v != ""}),
            missing_rate=sum(1 for v in values if v == "") / n,
        )
        for name, values in cols.items()
    ]
    return TableProfile(path=str(path), rows=count_rows_fast(path),
                        columns=profiles, head=head)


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
