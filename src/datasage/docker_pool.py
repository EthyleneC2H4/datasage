"""Docker 沙箱池（Phase B）：真实容器热池，接口对齐 FakeSandbox/SandboxPool。

与 sandbox_pool.py 的关系：
- Lease 语义一致：acquire() → (sandbox, warm, latency_ms)，release() 回收进热池；
- 延迟口径：WARM = 从热池取出容器 + 一次 `echo` exec 健康确认的真实耗时；
  COLD = 全新容器 create + start + 首次 exec 就绪的真实耗时。统计 p50/p95
  全部来自真实 acquire 序列，无固定演示值。
- 无 Docker 环境（CI/他人机器）：docker_available() 返回 False，测试 skip，
  Fake 路径永远是默认离线回退（mock-first 双轨制）。

隔离选项：
- network_isolated=True → network_mode="none"（容器内无网络出口）；
- read_only=True → 容器根文件系统只读；demo 数据经 volumes 只读挂载。

实测环境记录见 README「沙箱延迟」表（docker context/版本随表注明）。
依赖为 optional extra：datasage[sandbox]（docker SDK）。
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import docker
    from docker.models.containers import Container

DEFAULT_IMAGE = "python:3.12-slim"


def docker_available() -> bool:
    """Docker daemon 可达性探测（不可用时一切 Docker 测试/路径自动跳过）。"""
    try:
        import docker

        docker.from_env().ping()
        return True
    except Exception:
        return False


class DockerSandbox:
    """单容器沙箱：run_python(code) 接口对齐 FakeSandbox。"""

    def __init__(self, container: Container, sandbox_id: str) -> None:
        self.container = container
        self.sandbox_id = sandbox_id

    def run_python(self, code: str) -> str:
        exit_code, out = self.container.exec_run(
            ["python3", "-c", code], demux=False
        )
        text = out.decode("utf-8", errors="replace") if out else ""
        if exit_code not in (0, None):
            raise RuntimeError(
                f"[{self.sandbox_id}] exit={exit_code}: {text.strip()[:500]}"
            )
        return text

    def health_check(self) -> None:
        """热取延迟计量的组成部分：一次最小 exec 确认容器可执行。"""
        self.container.exec_run(["python3", "-c", "pass"])

    def destroy(self) -> None:
        try:
            self.container.remove(force=True)
        except Exception:
            pass


@dataclass
class DockerLease:
    sandbox: DockerSandbox
    warm: bool
    latency_ms: float
    _pool: DockerPool | None = field(default=None, repr=False)

    def release(self) -> None:
        if self._pool is not None:
            self._pool._recycle(self.sandbox)   # noqa: SLF001 — 池归属闭环（同 Fake 池）


@dataclass
class DockerPool:
    """容器热池：预启动常驻 + 租约回收；延迟实测（p50/p95 口径不变）。"""

    size: int = 2
    image: str = DEFAULT_IMAGE
    network_isolated: bool = True
    read_only: bool = False
    volumes: dict[str, dict[str, str]] = field(default_factory=dict)
    _idle: list[DockerSandbox] = field(default_factory=list)
    _all: list[DockerSandbox] = field(default_factory=list)
    _created: int = 0
    _latencies: list[float] = field(default_factory=list)
    _warm_flags: list[bool] = field(default_factory=list)
    _client: docker.DockerClient | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        import docker

        self._client = docker.from_env()
        self._ensure_image()
        for _ in range(self.size):
            self._idle.append(self._spawn())

    def _ensure_image(self) -> None:
        assert self._client is not None
        try:
            self._client.images.get(self.image)
        except Exception:
            print(f"[docker_pool] pulling image {self.image} ...")
            self._client.images.pull(self.image)

    def _spawn(self) -> DockerSandbox:
        assert self._client is not None
        self._created += 1
        sid = f"docker-sandbox-{self._created:03d}"
        t0 = time.perf_counter()
        container = self._client.containers.run(
            self.image,
            command=["sleep", "infinity"],
            detach=True,
            network_mode="none" if self.network_isolated else None,
            read_only=self.read_only,
            volumes=self.volumes or None,
        )
        box = DockerSandbox(container, sid)
        box.health_check()                      # 冷启动就绪 = 首次 exec 成功
        self._latencies.append((time.perf_counter() - t0) * 1000)
        self._warm_flags.append(False)
        self._all.append(box)
        return box

    def acquire(self) -> DockerLease:
        if self._idle:
            box = self._idle.pop()
            t0 = time.perf_counter()
            box.health_check()
            lat = (time.perf_counter() - t0) * 1000
            lease = DockerLease(box, warm=True, latency_ms=lat, _pool=self)
            self._latencies.append(lat)
            self._warm_flags.append(True)
        else:
            t0 = time.perf_counter()
            box = self._spawn()
            lat = (time.perf_counter() - t0) * 1000
            lease = DockerLease(box, warm=False, latency_ms=lat, _pool=self)
        return lease

    def _recycle(self, sandbox: DockerSandbox) -> None:
        self._idle.append(sandbox)

    def stats(self) -> dict:
        lat = self._latencies
        ordered = sorted(lat)
        return {
            "acquisitions": len(lat),
            "warm": sum(self._warm_flags),
            "cold": len(self._warm_flags) - sum(self._warm_flags),
            "p50_ms": statistics.median(lat) if lat else 0.0,
            "p95_ms": ordered[int(0.95 * (len(ordered) - 1))] if ordered else 0.0,
        }

    def close(self) -> None:
        for box in self._all:
            box.destroy()
        self._all.clear()
        self._idle.clear()


def measure_pool_latencies(size: int = 8, image: str = DEFAULT_IMAGE) -> dict:
    """基准测量：size 次 acquire（首 spawn 为 COLD，其余热取为 WARM）+ p50/p95。"""
    pool = DockerPool(size=size, image=image)
    try:
        leases = [pool.acquire() for _ in range(size)]
        for lease in leases:
            lease.release()
        return pool.stats()
    finally:
        pool.close()
