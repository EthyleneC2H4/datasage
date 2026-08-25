"""NemotronClient 重试/退避测试（ROADMAP §9.2-10）。

免费托管端点限流（429）与瞬时不可达是常态而非异常——没有重试，真模型消融
跑到一半就会硬失败。本文件全程 monkeypatch urllib.request.urlopen、sleep 注入
固定记录函数：无网络、无真实等待，离线确定性。
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from datasage.llm import ChatMessage, NemotronClient

MSGS = [ChatMessage("user", "ping")]


def _ok_body(content: str = "pong") -> io.BytesIO:
    return io.BytesIO(json.dumps(
        {"choices": [{"message": {"content": content}}]}).encode())


def _client(monkeypatch, outcomes: list, **kw) -> tuple[NemotronClient, dict]:
    """outcomes 按序弹出：BytesIO = 成功回包；Exception 实例 = urlopen 抛出。"""
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    sleeps: list[float] = []
    client = NemotronClient(api_key="test-key", backoff_s=2.0,
                            sleep=sleeps.append, **kw)
    monkeypatch.setattr("datasage.llm.urllib.request.urlopen", fake_urlopen)
    return client, {"calls": calls, "sleeps": sleeps}


def test_transient_429_retried_until_success(monkeypatch):
    client, rec = _client(monkeypatch, [
        urllib.error.HTTPError("u", 429, "rate limited", None, None),
        urllib.error.HTTPError("u", 429, "rate limited", None, None),
        _ok_body(),
    ])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 3                    # 首次 + 2 次重试
    assert rec["sleeps"] == [2.0, 4.0]               # 线性退避 n·backoff


def test_server_5xx_also_transient(monkeypatch):
    client, rec = _client(monkeypatch, [
        urllib.error.HTTPError("u", 503, "unavailable", None, None),
        _ok_body(),
    ])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 2


def test_non_retryable_http_error_fails_immediately(monkeypatch):
    client, rec = _client(monkeypatch, [
        urllib.error.HTTPError("u", 401, "bad key", None, None),
    ])
    with pytest.raises(RuntimeError, match="401"):
        client.chat(MSGS)
    assert rec["calls"]["n"] == 1                    # 不重试
    assert rec["sleeps"] == []


def test_exhaustion_raises_honestly(monkeypatch):
    outcomes = [urllib.error.HTTPError("u", 429, "rate limited", None, None)
                for _ in range(3)]                   # max_retries=2 → 共 3 次尝试
    client, rec = _client(monkeypatch, outcomes)
    with pytest.raises(RuntimeError, match="429|限流|重试"):
        client.chat(MSGS)
    assert rec["calls"]["n"] == 3


def test_network_unreachable_retried(monkeypatch):
    client, rec = _client(monkeypatch, [
        urllib.error.URLError("conn refused"),
        _ok_body(),
    ])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 2


def test_connection_reset_retried(monkeypatch):
    """read() 中途被对端掐断（keep-alive 掉线）直接抛 ConnectionResetError——
    不经 URLError 包装，必须同样视为瞬态。"""
    client, rec = _client(monkeypatch, [ConnectionResetError("reset"), _ok_body()])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 2


def test_malformed_200_body_is_transient(monkeypatch):
    """200 但响应体无 choices（网关错误页等）→ 瞬态重试，不得裸抛 KeyError。"""
    client, rec = _client(monkeypatch, [
        io.BytesIO(b'{"error": {"message": "upstream failure"}}'),
        _ok_body(),
    ])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 2


def test_null_content_treated_as_malformed(monkeypatch):
    """choices[0].message.content 为 null → 同样按畸形体重试。"""
    null_body = io.BytesIO(
        json.dumps({"choices": [{"message": {"content": None}}]}).encode())
    client, rec = _client(monkeypatch, [null_body, _ok_body()])
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 2


def test_negative_max_retries_clamped_to_single_attempt(monkeypatch):
    """max_retries 负值钳制为至少一次尝试——零次尝试还报『连续 N 次失败』是说谎。"""
    client, rec = _client(monkeypatch, [_ok_body()], max_retries=-5)
    assert client.chat(MSGS) == "pong"
    assert rec["calls"]["n"] == 1
