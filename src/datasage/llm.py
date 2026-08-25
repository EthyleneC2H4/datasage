"""LLM 接入层（Phase C）：NVIDIA 免费托管 Nemotron 端点 + 离线确定性替身。

硬约束落地：
- 免费红线：仅支持 NVIDIA 托管免费端点（OpenAI-compatible /chat/completions），
  禁止一切付费 API；
- key 只从环境变量 NVIDIA_API_KEY 读取，严禁写死或入库；
- 零新依赖：urllib 标准库直连，不引入 openai SDK；
- mock-first：ScriptedLLM 是离线确定性替身——按序回放预设响应，测试与
  `datasage ask --offline` 演示全走它，无网络、无随机。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

NEMOTRON_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/llama-3.3-nemotron-super-49b-v1"
API_KEY_ENV = "NVIDIA_API_KEY"


@dataclass
class ChatMessage:
    role: str          # system / user / assistant
    content: str


class LLMBackend:
    def chat(self, messages: list[ChatMessage], temperature: float = 0.2,
             max_tokens: int = 1024) -> str:
        raise NotImplementedError


class ScriptedLLM(LLMBackend):
    """离线确定性替身：按序回放预设响应，队列空则断言失败（测试可发现脚本不足）。"""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls: list[list[ChatMessage]] = []

    def chat(self, messages: list[ChatMessage], temperature: float = 0.2,
             max_tokens: int = 1024) -> str:
        self.calls.append(messages)
        if not self.responses:
            raise AssertionError("ScriptedLLM 响应队列已耗尽")
        return self.responses.pop(0)


class NemotronClient(LLMBackend):
    """NVIDIA 免费托管端点（OpenAI-compatible）。api_key 缺省从环境变量读取。

    免费端点限流（429）与瞬时不可达是常态而非异常（ROADMAP §9.2-10）：429/5xx/
    连接类错误/超时/200 但响应体畸形（缺 choices、content=null）一律视为瞬态，
    按 n·backoff_s 线性退避重试，耗尽后如实抛 RuntimeError；max_retries 负值钳制
    为单次尝试。不读 Retry-After 头（免费端点无强约定）；4xx 其余错误（如 key
    无效）不重试，立即失败。sleep 参数供测试注入，保证离线确定性。
    """

    def __init__(self, model: str = DEFAULT_MODEL,
                 base_url: str = NEMOTRON_BASE_URL,
                 api_key: str | None = None, timeout_s: float = 60.0,
                 max_retries: int = 2, backoff_s: float = 2.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or os.environ.get(API_KEY_ENV, "")
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self._sleep = sleep

    @classmethod
    def available(cls) -> bool:
        return bool(os.environ.get(API_KEY_ENV))

    def chat(self, messages: list[ChatMessage], temperature: float = 0.2,
             max_tokens: int = 1024) -> str:
        if not self.api_key:
            raise RuntimeError(
                f"缺少 API key：请设置环境变量 {API_KEY_ENV}"
                "（NVIDIA 免费托管端点，本项目禁止付费 API）"
            )
        payload = json.dumps({
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode()
        attempts = max(1, self.max_retries + 1)
        err: Exception | None = None
        for attempt in range(attempts):
            if attempt:
                self._sleep(self.backoff_s * attempt)   # 线性退避：第 n 次重试等 n·backoff
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw = resp.read().decode()
                content = json.loads(raw)["choices"][0]["message"]["content"]
                if isinstance(content, str):
                    return content
                err = RuntimeError("Nemotron 响应体畸形：content 非字符串")
            except urllib.error.HTTPError as exc:
                if exc.code != 429 and exc.code < 500:
                    raise RuntimeError(f"Nemotron 端点 HTTP {exc.code}") from exc
                err = exc                               # 瞬态：退避后重试
            except (urllib.error.URLError, TimeoutError,
                    ConnectionError) as exc:            # 含 read() 中途的连接重置
                err = exc
            except (KeyError, IndexError, json.JSONDecodeError) as exc:
                err = RuntimeError(f"Nemotron 响应体畸形（缺 choices/message 结构）: {exc}")
        raise RuntimeError(
            f"Nemotron 端点连续 {attempts} 次瞬态失败（限流/超时/不可达/响应体畸形），"
            f"已线性退避重试: {err}"
        ) from err


def make_backend(backend: str = "auto") -> LLMBackend:
    """auto: 有 env key 走真端点，否则离线 ScriptedLLM 由调用方显式提供。"""
    if backend == "nemotron" or (backend == "auto" and NemotronClient.available()):
        return NemotronClient()
    raise ValueError("offline 模式必须显式传入 ScriptedLLM（mock-first：不静默联网）")
