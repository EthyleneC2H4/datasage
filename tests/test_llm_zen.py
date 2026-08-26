"""ZenClient（opencode zen 免费档）接入测试——全程 urlopen 打桩，离线确定性。

红线落地为结构门禁：ZenClient 只接受官方价目表核实过的免费模型 ID（白名单），
付费模型在构造期即拒绝，不存在「跑起来才知道花钱」的路径。免费档是限时推广，
白名单必须随官方文档复核后人工更新（常量处注明核实日期与出处）。
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from datasage.llm import ChatMessage, ZenClient

MSGS = [ChatMessage("user", "ping")]

# 2026-08-26 官方价目表核实的 8 个 $0 模型（限时推广，随时可能下线）
FREE_MODELS_DOCS_VERIFIED = [
    "big-pickle",
    "x-preview-f-free",
    "mimo-v2.5-free",
    "hy3-free",
    "nemotron-3-ultra-free",
    "nemotron-3.5-lightning-free",
    "muse-spark-1.2-contributor-free",
    "deepseek-v4-flash-free",
]


def _ok_body(content: str = "pong") -> io.BytesIO:
    return io.BytesIO(json.dumps(
        {"choices": [{"message": {"content": content}}]}).encode())


def _capture(monkeypatch, outcome: io.BytesIO | Exception):
    calls: list = []

    def fake_urlopen(req, timeout=None):
        calls.append(req)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("datasage.llm.urllib.request.urlopen", fake_urlopen)
    return calls


def test_zen_client_posts_to_zen_endpoint(monkeypatch):
    calls = _capture(monkeypatch, _ok_body())
    client = ZenClient(model="nemotron-3-ultra-free", api_key="zk-123")
    assert client.chat(MSGS) == "pong"
    req = calls[0]
    assert req.full_url == "https://opencode.ai/zen/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer zk-123"
    payload = json.loads(req.data)
    assert payload["model"] == "nemotron-3-ultra-free"


def test_zen_client_sends_custom_user_agent(monkeypatch):
    """网关在 Cloudflare 后按 UA 拦默认 python UA（实测 403 error 1010）——
    客户端必须带可识别的 User-Agent，这是集成事实而非可选优化。"""
    calls = _capture(monkeypatch, _ok_body())
    ZenClient(api_key="k").chat(MSGS)
    ua = calls[0].get_header("User-agent")
    assert ua and "datasage" in ua


def test_zen_client_rejects_paid_model_at_construction():
    """免费红线的结构性执行：付费模型 ID 在构造期拒绝，请求根本不会发生。"""
    with pytest.raises(RuntimeError, match="免费"):
        ZenClient(model="claude-opus-5", api_key="k")


@pytest.mark.parametrize("model", FREE_MODELS_DOCS_VERIFIED)
def test_zen_free_whitelist_covers_docs_verified_models(model):
    """白名单与官方价目表核实结果一致：8 个 $0 模型全部可构造。"""
    assert ZenClient(model=model, api_key="k").model == model


def test_zen_default_model_is_free():
    from datasage.llm import ZEN_FREE_MODELS

    assert ZenClient.DEFAULT_MODEL in ZEN_FREE_MODELS


def test_zen_available_gates_on_env(monkeypatch):
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    assert not ZenClient.available()
    monkeypatch.setenv("OPENCODE_API_KEY", "x")
    assert ZenClient.available()


def test_zen_chat_without_key_fails_with_env_hint():
    client = ZenClient(api_key="")
    with pytest.raises(RuntimeError, match="OPENCODE_API_KEY"):
        client.chat(MSGS)


def test_zen_transient_429_still_retried_via_shared_machinery(monkeypatch):
    """重试/退避机制来自共享基类：429 线性退避行为与 Nemotron 完全同口径。"""
    sleeps: list[float] = []
    outcomes = [urllib.error.HTTPError("u", 429, "rate limited", None, None),
                _ok_body()]
    calls = _capture(monkeypatch, outcomes[0])
    # 多回包需要可变队列：重写桩按序弹出
    def fake_urlopen(req, timeout=None):
        calls.append(req)
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr("datasage.llm.urllib.request.urlopen", fake_urlopen)
    client = ZenClient(api_key="k", backoff_s=2.0, sleep=sleeps.append)
    assert client.chat(MSGS) == "pong"
    assert sleeps == [2.0]


def test_nemotron_client_keeps_endpoint_and_gains_user_agent(monkeypatch):
    """重构回归钉：Nemotron 端点/key 行为零变化；UA 头对两个端点统一生效。"""
    calls = _capture(monkeypatch, _ok_body())
    from datasage.llm import NemotronClient

    client = NemotronClient(api_key="nk")
    assert client.chat(MSGS) == "pong"
    req = calls[0]
    assert req.full_url.startswith("https://integrate.api.nvidia.com/v1/")
    assert req.get_header("Authorization") == "Bearer nk"
    assert req.get_header("User-agent") and "datasage" in req.get_header("User-agent")
