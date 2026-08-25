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
        tree = ast.parse(expr, mode="eval")

        class SafeArith(ast.NodeVisitor):
            ALLOWED = (
                ast.Expression, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
                ast.UnaryOp, ast.USub, ast.UAdd, ast.Load, ast.Name, ast.Constant,
            )

            def generic_visit(self, node):
                if not isinstance(node, self.ALLOWED):
                    raise ValueError(f"表达式含不允许的语法: {type(node).__name__}")
                super().generic_visit(node)

        SafeArith().visit(tree)
        env: dict[str, object] = {"__builtins__": {}}
        env.update(self.namespace)

        def _names(node, acc):
            for nd in ast.walk(node):
                if isinstance(nd, ast.Name):
                    acc.add(nd.id)
            return acc

        for nm in _names(tree, set()):
            if nm not in env:
                raise NameError(f"name '{nm}' is not defined")
        return float(eval(compile(tree, "<expr>", "eval"), env))  # noqa: S307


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
