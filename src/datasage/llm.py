"""LLM 接入层（Phase C）：免费端点接入 + 离线确定性替身。

硬约束落地：
- 免费红线：仅支持核实过 $0 的免费档端点——NVIDIA 托管 Nemotron 与
  opencode zen 免费模型白名单（OpenAI-compatible /chat/completions），
  禁止一切付费 API；zen 侧付费模型在构造期即被白名单拒绝（结构性执行，
  不存在「跑起来才知道花钱」的路径）；
- key 只从环境变量读取（NVIDIA_API_KEY / OPENCODE_API_KEY），严禁写死或入库；
- 零新依赖：urllib 标准库直连，不引入 openai SDK；
- mock-first：ScriptedLLM 是离线确定性替身——按序回放预设响应，测试与
  `datasage ask --offline` 演示全走它，无网络、无随机。

集成事实：两个网关都在 CDN/反代后，zen 的 Cloudflare 按 User-Agent 拦截
默认 python UA（实测 HTTP 403 error 1010），因此请求统一带 datasage UA。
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

ZEN_BASE_URL = "https://opencode.ai/zen/v1"
ZEN_API_KEY_ENV = "OPENCODE_API_KEY"

# opencode zen 免费模型白名单。2026-08-26 按官方价目表逐行核实全部 $0
# （限时推广，随时可能到期下线）；新增 ID 必须先复核价目再入列——这是
# 免费红线的结构性执行面，不是文档性约定。
ZEN_FREE_MODELS = frozenset({
    "big-pickle",
    "x-preview-f-free",
    "mimo-v2.5-free",
    "hy3-free",
    "nemotron-3-ultra-free",
    "nemotron-3.5-lightning-free",
    "muse-spark-1.2-contributor-free",
    "deepseek-v4-flash-free",
})

USER_AGENT = "datasage/1.0 (grounded-analytics-agent)"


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


class OpenAICompatClient(LLMBackend):
    """OpenAI-compatible 免费端点基类：子类声明端点三元组即可复用全部
    重试/退避机制。api_key 缺省从环境变量读取。

    免费端点限流（429）与瞬时不可达是常态而非异常（ROADMAP §9.2-10）：429/5xx/
    连接类错误/超时/200 但响应体畸形（缺 choices、content=null）一律视为瞬态，
    按 n·backoff_s 线性退避重试，耗尽后如实抛 RuntimeError；max_retries 负值钳制
    为单次尝试。不读 Retry-After 头（免费端点无强约定）；4xx 其余错误（如 key
    无效）不重试，立即失败。sleep 参数供测试注入，保证离线确定性。
    """

    DEFAULT_MODEL: str = ""
    BASE_URL: str = ""
    API_KEY_ENV: str = ""
    LABEL: str = ""                     # 错误消息里的端点名

    def __init__(self, model: str | None = None,
                 base_url: str | None = None,
                 api_key: str | None = None, timeout_s: float = 60.0,
                 max_retries: int = 2, backoff_s: float = 2.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.model = model if model is not None else self.DEFAULT_MODEL
        self.base_url = (base_url or self.BASE_URL).rstrip("/")
        self.api_key = api_key or os.environ.get(self.API_KEY_ENV, "")
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self._sleep = sleep

    @classmethod
    def available(cls) -> bool:
        return bool(os.environ.get(cls.API_KEY_ENV))

    def chat(self, messages: list[ChatMessage], temperature: float = 0.2,
             max_tokens: int = 1024) -> str:
        if not self.api_key:
            raise RuntimeError(
                f"缺少 API key：请设置环境变量 {self.API_KEY_ENV}"
                f"（{self.LABEL} 免费端点，本项目禁止付费 API）"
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
                    "User-Agent": USER_AGENT,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw = resp.read().decode()
                content = json.loads(raw)["choices"][0]["message"]["content"]
                if isinstance(content, str):
                    return content
                err = RuntimeError(f"{self.LABEL} 响应体畸形：content 非字符串")
            except urllib.error.HTTPError as exc:
                if exc.code != 429 and exc.code < 500:
                    raise RuntimeError(
                        f"{self.LABEL} 端点 HTTP {exc.code}") from exc
                err = exc                               # 瞬态：退避后重试
            except (urllib.error.URLError, TimeoutError,
                    ConnectionError) as exc:            # 含 read() 中途的连接重置
                err = exc
            except (KeyError, IndexError, json.JSONDecodeError) as exc:
                err = RuntimeError(
                    f"{self.LABEL} 响应体畸形（缺 choices/message 结构）: {exc}")
        raise RuntimeError(
            f"{self.LABEL} 端点连续 {attempts} 次瞬态失败（限流/超时/不可达/响应体畸形），"
            f"已线性退避重试: {err}"
        ) from err


class NemotronClient(OpenAICompatClient):
    """NVIDIA 免费托管端点。行为与抽取前完全一致（tests/test_llm_retry.py 钉）。"""

    DEFAULT_MODEL = DEFAULT_MODEL
    BASE_URL = NEMOTRON_BASE_URL
    API_KEY_ENV = API_KEY_ENV
    LABEL = "Nemotron"


class ZenClient(OpenAICompatClient):
    """opencode zen 免费档端点。免费红线在此结构性执行：模型不在
    ZEN_FREE_MODELS 白名单（官方价目表核实过的 $0 集）就在构造期拒绝，
    请求根本不会发生。默认模型取实测可用的 nemotron-3-ultra-free
    （规划一次成型、与既有 Nemotron 血统连续；2026-08-26 冒烟核实）。"""

    DEFAULT_MODEL = "nemotron-3-ultra-free"
    BASE_URL = ZEN_BASE_URL
    API_KEY_ENV = ZEN_API_KEY_ENV
    LABEL = "Zen"

    def __init__(self, model: str | None = None, **kw) -> None:
        super().__init__(model=model, **kw)
        if self.model not in ZEN_FREE_MODELS:
            raise RuntimeError(
                f"免费红线：模型 {self.model!r} 不在 zen 免费白名单内。"
                "只允许使用官方价目表核实的 $0 模型；若 zen 新增免费档，"
                "先复核价目再更新 llm.ZEN_FREE_MODELS")


def make_backend(backend: str = "auto") -> LLMBackend:
    """auto: 有 NVIDIA key 走真端点，否则离线 ScriptedLLM 由调用方显式提供；
    "zen": 显式选 zen 免费档（需 OPENCODE_API_KEY）。"""
    if backend == "zen":
        return ZenClient()
    if backend == "nemotron" or (backend == "auto" and NemotronClient.available()):
        return NemotronClient()
    raise ValueError("offline 模式必须显式传入 ScriptedLLM（mock-first：不静默联网）")
