# DuckDB 下推基准（Phase D）

- 数据: `data/synth_5000000.csv`（确定性合成，5,000,000 行 / 131.9 MB，无随机成分可复现）
- 任务口径: 按 city_id 分组的净额聚合 `SUM(qty*price*(1-discount))`；
- 内存口径: 子进程 `ru_maxrss` 峰值（macOS 字节/Linux KB 统一换算为 MB），含解释器自身开销；
- 环境: macOS arm64 (Darwin), Python 3.12.0, DuckDB/pandas 版本见 uv.lock。

| 引擎 | 耗时(s) | 峰值内存(MB) | 加载策略 |
|---|---|---|---|
| pandas 全量 | 1.05 | 540.6 | 整表读入内存 |
| duckdb 下推 | 0.29 | 126.4 | 列裁剪+类型化读取+聚合下推 |

> 下推相对全量：耗时 3.6×、峰值内存 4.3×。
> duckdb 受控配置: threads=4, memory_limit='512MB'；列类型由画像 schema 机械翻译（int→BIGINT / float→DOUBLE），跳过嗅探；
> 耗时只含计算段（import/连接先于计时）；峰值内存为子进程 ru_maxrss，含解释器与库自身开销。
