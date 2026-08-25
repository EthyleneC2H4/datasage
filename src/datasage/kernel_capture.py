"""内核代理：iopub 四类消息捕获 + 可信数值来源绑定（jupyter_client 思想 mini 版）。

核心立场（提案 §4.1.1）：只有 execute_result（单元格最后表达式返回值，经变量绑定）
进入可信数值集合；stream(stdout/print) 不入可信集——print 出来的字符串未经结构化
解析，恰是幻觉温床。这是架构约束，不是提示词约定。

MVP 用 FakeKernel（确定性微型赋值求值器）替代真 jupyter 内核：接口对齐
execute(code) -> list[Msg]，W1 换 KernelManager 时只替换本模块。
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Literal

MsgType = Literal["stream", "execute_result", "error", "display_data"]

ASSIGN_RE = re.compile(r"^([a-zA-Z_]\w*)\s*=\s*(.+)$")


@dataclass
class Msg:
    type: MsgType
    content: dict


class TrustedValues:
    """会话级可信数值集合：仅由 execute_result 消息登记。"""

    def __init__(self) -> None:
        self._values: dict[str, float] = {}
        self.provenance: list[tuple[str, str]] = []   # (变量名, 来源消息类型)

    def register_from(self, msgs: list[Msg]) -> int:
        """从一批 iopub 消息登记 execute_result；返回新登记数量。"""
        added = 0
        for m in msgs:
            if m.type != "execute_result":
                continue
            name, val = m.content["variable"], m.content["value"]
            if name not in self._values:
                added += 1
            self._values[name] = float(val)
            self.provenance.append((name, m.type))
        return added

    def values(self) -> dict[str, float]:
        return dict(self._values)

    def __contains__(self, name: str) -> bool:
        return name in self._values


class FakeKernel:
    """确定性微型内核：支持 `var = 表达式`、print(...)、raise、# 注释。

    表达式经 ast 白名单求值（字面量/四则/已知变量），未定义名字产生 error 消息
    （对应真实内核的 NameError 栈回传）。
    """

    def __init__(self) -> None:
        self.namespace: dict[str, float] = {}
        self.execution_count = 0

    def execute(self, code: str) -> list[Msg]:
        msgs: list[Msg] = []
        self.execution_count += 1
        for raw_line in code.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("print(") and line.endswith(")"):
                msgs.append(Msg("stream",
                                {"text": line[6:-1].strip("'\"") + "\n"}))
                continue
            if line.startswith("raise"):
                msgs.append(Msg("error", {
                    "ename": "RuntimeError",
                    "evalue": line[5:].strip().strip("'\""),
                    "traceback": [f"cell {self.execution_count}: {line}"],
                }))
                break
            if line.startswith("show(") and line.endswith(")"):   # 图表占位
                msgs.append(Msg("display_data",
                                {"format": "image/png", "data": "<b64-mock>"}))
                continue
            m = ASSIGN_RE.match(line)
            if not m:
                msgs.append(Msg("error", {
                    "ename": "SyntaxError",
                    "evalue": f"cannot execute: {line}",
                    "traceback": [],
                }))
                break
            name, expr = m.group(1), m.group(2)
            try:
                val = self._eval(expr)
            except (NameError, ValueError) as exc:
                msgs.append(Msg("error", {
                    "ename": type(exc).__name__,
                    "evalue": str(exc),
                    "traceback": [f"cell {self.execution_count}: {line}"],
                }))
                break
            self.namespace[name] = val
            msgs.append(Msg("execute_result", {"variable": name, "value": val}))
        return msgs

    def _eval(self, expr: str) -> float:
        from .restricted import validate_expression

        tree = ast.parse(expr, mode="eval")
        violations = validate_expression(tree)   # 白名单单一来源：restricted.py
        if violations:
            raise ValueError(violations[0])
        env: dict[str, object] = {"__builtins__": {}}
        env.update({k: v for k, v in _SAFE_BUILTINS.items()})
        env.update(self.namespace)

        def _names(node, acc):
            for nd in ast.walk(node):
                if isinstance(nd, ast.Name):
                    acc.add(nd.id)
            return acc

        # 推导式目标变量（for r in rows 的 r）由推导式自身作用域绑定，
        # 不要求预定义——否则合法聚合子集代码会被误杀为 NameError。
        bound: set[str] = set()
        for nd in ast.walk(tree):
            if isinstance(nd, ast.comprehension):
                bound |= _names(nd.target, set())
        for nm in _names(tree, set()) - bound:
            if nm not in env:
                raise NameError(f"name '{nm}' is not defined")
        return float(eval(compile(tree, "<expr>", "eval"), env))  # noqa: S307


# 受限子集的调用面（restricted.ALLOWED_CALLS）：内建实现注入求值环境，
# 未定义名检查据此放行这些名字。
_SAFE_BUILTINS: dict[str, object] = {
    "sum": sum, "len": len, "min": min, "max": max,
    "round": round, "abs": abs, "float": float, "int": int,
}


@dataclass
class Session:
    """一次分析会话 = 内核 + 可信集（校验器的数据面）。

    provider="fake"（默认，离线确定性）/ "real"（jupyter_client 真内核，
    需安装 datasage[kernel] extra）。测试全走 fake；real 与 fake 的可信集
    口径由 test_real_kernel.py 等价性测试钉死。
    """

    provider: Literal["fake", "real"] = "fake"
    trusted: TrustedValues = field(default_factory=TrustedValues)
    kernel: FakeKernel = field(init=False)

    def __post_init__(self) -> None:
        if self.provider == "real":
            from .real_kernel import RealKernel

            self.kernel = RealKernel()
        else:
            self.kernel = FakeKernel()

    def run(self, code: str) -> list[Msg]:
        msgs = self.kernel.execute(code)
        self.trusted.register_from(msgs)
        return msgs

    def seed_namespace(self, namespace: dict) -> None:
        """装配命名空间：预置 bootstrap 输入数据（如 rows），两条 provider 同语义。

        seed 是调用方提供的输入数据，不是分析产出：两侧都不把 seed 登记进
        可信集——可信集只认会话执行产生的 execute_result。
        前置校验（键=合法标识符、值=repr 字面量往返）是装配可信边界的结构性
        执行而非约定：real 分支会把值插值成 Python 源码执行，非字面量值
        （如自定义 __repr__ 返回任意代码的对象）等于绕过静态门禁注入内核。
        校验对 fake 同样生效——契约统一，fake 早失败，杜绝「fake 能跑 real 炸」。
        - fake: 直接写入替身内核命名空间（其 dict 即内核状态）；
        - real: 合成装配 cell 执行。seed 属可信装配代码而非 LLM 生成物，
          不经受限 DSL 白名单；返回消息刻意丢弃——非 float 绑定在 real 上
          本就不入可信集（parse_float_repr 为 None），float seed 随消息一并
          丢弃以保持与 fake 完全同口径。
        """
        if not namespace:
            return
        for name, value in namespace.items():
            if not name.isidentifier():
                raise RuntimeError(f"seed 装配前置校验拒绝：变量名必须是合法标识符, got {name!r}")
            try:
                ast.literal_eval(repr(value))
            except (ValueError, SyntaxError, MemoryError, RecursionError) as exc:
                raise RuntimeError(
                    f"seed 装配前置校验拒绝：{name!r} 的值必须可字面量表示"
                    "（装配 cell 会按源码执行，防注入）"
                ) from exc
        if self.provider == "fake":
            self.kernel.namespace.update(namespace)
            return
        lines = "\n".join(f"{name} = {value!r}" for name, value in namespace.items())
        msgs = self.kernel.execute(lines)
        if any(m.type == "error" for m in msgs):
            # 装配失败必须抛错而非静默半装配（seed 值须可字面量表示）
            raise RuntimeError(
                "seed 装配 cell 执行失败: "
                f"{msgs[0].content.get('ename', '')}: {msgs[0].content.get('evalue', '')}"
            )
