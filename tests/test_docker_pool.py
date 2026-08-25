"""Docker 沙箱池测试（Phase B）：真实 acquire 序列延迟统计 + 隔离验证。

无 Docker 环境（CI/他人机器）整文件 skip，离线默认路径不受影响。
"""

from __future__ import annotations

import pytest

pytest.importorskip("docker")

from datasage.docker_pool import (  # noqa: E402
    DockerPool,
    docker_available,
)

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not docker_available(), reason="Docker daemon 不可达"),
]


@pytest.fixture()
def pool():
    p = DockerPool(size=1)
    yield p
    p.close()


def test_pool_acquire_release_recycle(pool):
    lease = pool.acquire()
    out = lease.sandbox.run_python("print(40 + 2)")
    assert "42" in out
    sid = lease.sandbox.sandbox_id
    lease.release()
    assert pool.acquire().sandbox.sandbox_id == sid   # 回收后热复用同一容器


def test_warm_latency_faster_than_cold_spawn(pool):
    """实测口径：热取（健康检查 echo）应显著快于全新容器 spawn。"""
    warm = pool.acquire()
    warm.release()
    cold_ms = min(
        pool._latencies[i]                     # noqa: SLF001 — 断言用读访问
        for i, w in enumerate(pool._warm_flags) if not w
    )
    warm_ms = min(
        pool._latencies[i]
        for i, w in enumerate(pool._warm_flags) if w
    )
    assert warm_ms < cold_ms
    assert pool.stats()["warm"] >= 1 and pool.stats()["cold"] >= 1


def test_network_isolation_no_egress(tmp_path):
    """network_mode=none：容器内无网络出口，socket 连接必须失败。"""
    p = DockerPool(size=0)
    try:
        box = p._spawn()
        with pytest.raises(RuntimeError, match="exit"):
            box.run_python(
                "import socket\n"
                "socket.create_connection(('1.1.1.1', 443), timeout=3)\n"
            )
    finally:
        p.close()


def test_readonly_mount_demo_data(tmp_path):
    """demo 数据只读挂载：容器内可读、不可写。"""
    (tmp_path / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    p = DockerPool(size=0, volumes={str(tmp_path): {"bind": "/data", "mode": "ro"}})
    try:
        box = p._spawn()
        assert "1,2" in box.run_python("print(open('/data/data.csv').read())")
        with pytest.raises(RuntimeError, match="exit"):
            box.run_python("open('/data/evil.csv', 'w').write('x')\n")
    finally:
        p.close()


def test_stats_p50_p95_from_real_sequence():
    """p50/p95 来自真实 acquire 序列（Phase B DoD），非固定演示值。"""
    p = DockerPool(size=2)
    try:
        leases = [p.acquire() for _ in range(4)]
        for lease in leases:
            lease.release()
        s = p.stats()
        assert s["acquisitions"] >= 6          # 2 次 pre-spawn + 4 次 acquire
        assert s["p50_ms"] > 0 and s["p95_ms"] >= s["p50_ms"]
        assert s["warm"] + s["cold"] == s["acquisitions"]
    finally:
        p.close()
