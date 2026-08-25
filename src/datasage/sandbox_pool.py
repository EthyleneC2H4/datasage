"""容器热池 mini 版：预启动常驻沙箱 + 租约回收（冷启 2-4s → 热取 <300ms）。

MVP 用确定性 FakeSandbox 替代 docker 容器（接口对齐 acquire/release），
延迟数字为固定演示值——真 Docker 接入见 docker_pool.py（Phase B）：
真实测量 WARM p50≈50-56ms / COLD≈210-295ms（Docker Desktop 28.5.1 /
macOS arm64，`sleep infinity` 容器 + 首次 exec 就绪口径），README 表格为准。
本模块常量保留为离线演示值（测试断言依赖其确定性）。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

WARM_MS = 180.0
COLD_MS = 2400.0


class FakeSandbox:
    def __init__(self, sandbox_id: str) -> None:
        self.sandbox_id = sandbox_id

    def run_python(self, code: str) -> str:
        return f"[{self.sandbox_id}] executed {len(code)} chars"


@dataclass
class Lease:
    sandbox: FakeSandbox
    warm: bool
    latency_ms: float

    def release(self) -> None:
        self.sandbox._pool._recycle(self.sandbox)   # noqa: SLF001 — 池归属闭环


@dataclass
class SandboxPool:
    size: int = 2
    _idle: list[FakeSandbox] = field(default_factory=list)
    _created: int = 0
    _latencies: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        for i in range(self.size):
            self._idle.append(self._spawn())

    def _spawn(self) -> FakeSandbox:
        self._created += 1
        return FakeSandbox(f"sandbox-{self._created:03d}")

    def acquire(self) -> Lease:
        if self._idle:
            lease = Lease(self._idle.pop(), warm=True, latency_ms=WARM_MS)
        else:
            lease = Lease(self._spawn(), warm=False, latency_ms=COLD_MS)
        lease.sandbox._pool = self   # type: ignore[attr-defined]
        self._latencies.append(lease.latency_ms)
        return lease

    def _recycle(self, sandbox: FakeSandbox) -> None:
        self._idle.append(sandbox)

    def stats(self) -> dict:
        lat = self._latencies
        return {
            "acquisitions": len(lat),
            "warm": sum(1 for x in lat if x == WARM_MS),
            "cold": sum(1 for x in lat if x == COLD_MS),
            "p50_ms": statistics.median(lat) if lat else 0.0,
            "p95_ms": sorted(lat)[int(0.95 * (len(lat) - 1))] if lat else 0.0,
        }
