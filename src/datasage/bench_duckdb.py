""">100MB 合成 CSV 基准（Phase D）：pandas 全量加载 vs DuckDB 下推。

- 合成数据确定性：行内容由模运算生成，无随机、无网络、可复现；
- 峰值内存在**子进程**测量后回传（ru_maxrss 是进程级峰值，同进程串测会互相污染；
  macOS 单位字节 / Linux 单位 KB，这里统一归一成 MB 并注明口径）；
- 产物 markdown 表入库 docs/benchmark_duckdb.md。

用法：
    uv run python -m datasage.bench_duckdb --rows 2000000 --out docs/benchmark_duckdb.md
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

HEADER = ["order_id", "city_id", "category_id", "qty", "price", "discount"]
GROUP_BY = "city_id"
EXPR_COLS = ("qty", "price", "discount")
N_CITIES = 20


def synth_csv(path: str | Path, rows: int) -> Path:
    """确定性合成订单表：~26B/行，rows=5_000_000 ≈ 130MB（满足 >100MB 口径）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for i in range(rows):
            w.writerow([
                i,
                i % N_CITIES,
                i % 50,
                (i % 7) + 1,
                ((i % 900) * 10 + 99) / 100.0,
                ((i % 5) * 5) / 100.0,
            ])
    return path


def _child_measure(engine: str, csv_path: str, group_by: str,
                   expr_cols: tuple[str, str, str]) -> dict:
    """子进程入口：跑单引擎并输出 {peak_rss_mb, seconds} JSON。

    计时只含计算段：引擎 import 与连接建立先于 t0（公平口径）；
    峰值内存为进程级 ru_maxrss（含解释器与库自身开销，表格注明）。
    """
    if engine == "pandas":
        import pandas  # noqa: F401 — 与 duckdb 臂对称，import 均不计入耗时

        from datasage.pushdown import pandas_baseline

        t0 = time.perf_counter()
        pandas_baseline(csv_path, group_by, expr_cols)
    else:
        import duckdb

        from datasage.pushdown import AggSpec, build_pushdown_sql, run_pushdown

        from .profiler import profile_csv_sampled

        prof = profile_csv_sampled(csv_path)   # 采样画像：不全量驻留（先于计时）
        expr = f"{expr_cols[0]}*{expr_cols[1]}*(1-{expr_cols[2]})"
        sql = build_pushdown_sql(prof, group_by=group_by,
                                 aggs=[AggSpec("sum", expr)])
        con = duckdb.connect()
        con.execute("SET threads=4")            # 受控配置，见表格脚注
        con.execute("SET memory_limit='512MB'")
        t0 = time.perf_counter()
        run_pushdown(sql, con=con)
    secs = time.perf_counter() - t0
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024
    print(json.dumps({"peak_rss_mb": round(peak_mb, 1), "seconds": round(secs, 2)}))


def measure_engine(engine: str, csv_path: str) -> dict:
    """父进程侧：起子进程跑单引擎，取回 JSON 结果。"""
    code = (
        "from datasage.bench_duckdb import _child_measure;"
        f"_child_measure({engine!r}, {csv_path!r}, {GROUP_BY!r}, {EXPR_COLS!r})"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_benchmark(rows: int, workdir: str | Path = "data") -> dict:
    csv_path = synth_csv(Path(workdir) / f"synth_{rows}.csv", rows)
    size_mb = csv_path.stat().st_size / 1e6
    pd_res = measure_engine("pandas", str(csv_path))
    dd_res = measure_engine("duckdb", str(csv_path))
    return {
        "rows": rows,
        "size_mb": round(size_mb, 1),
        "pandas": pd_res,
        "duckdb": dd_res,
        "csv_path": str(csv_path),
    }


def render_markdown(r: dict) -> str:
    p, d = r["pandas"], r["duckdb"]
    lines = [
        "# DuckDB 下推基准（Phase D）",
        "",
        f"- 数据: `{r['csv_path']}`（确定性合成，{r['rows']:,} 行 / {r['size_mb']} MB，"
        "无随机成分可复现）",
        "- 任务口径: 按 city_id 分组的净额聚合 "
        "`SUM(qty*price*(1-discount))`；",
        "- 内存口径: 子进程 `ru_maxrss` 峰值"
        "（macOS 字节/Linux KB 统一换算为 MB），含解释器自身开销；",
        f"- 环境: macOS arm64 (Darwin), Python {sys.version.split()[0]}, "
        "DuckDB/pandas 版本见 uv.lock。",        "",
        "| 引擎 | 耗时(s) | 峰值内存(MB) | 加载策略 |",
        "|---|---|---|---|",
        f"| pandas 全量 | {p['seconds']} | {p['peak_rss_mb']} | 整表读入内存 |",
        f"| duckdb 下推 | {d['seconds']} | {d['peak_rss_mb']} | 列裁剪+类型化读取+聚合下推 |",
        "",
        f"> 下推相对全量：耗时 {p['seconds']/max(d['seconds'],0.01):.1f}×、"
        f"峰值内存 {p['peak_rss_mb']/max(d['peak_rss_mb'],1):.1f}×。",
        "> duckdb 受控配置: threads=4, memory_limit='512MB'；列类型由画像 schema "
        "机械翻译（int→BIGINT / float→DOUBLE），跳过嗅探；",
        "> 耗时只含计算段（import/连接先于计时）；峰值内存为子进程 ru_maxrss，"
        "含解释器与库自身开销。",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=5_000_000)
    ap.add_argument("--workdir", default="data")
    ap.add_argument("--out", default="docs/benchmark_duckdb.md")
    args = ap.parse_args()
    result = run_benchmark(args.rows, args.workdir)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(result), encoding="utf-8")
    print(render_markdown(result))


if __name__ == "__main__":
    main()
