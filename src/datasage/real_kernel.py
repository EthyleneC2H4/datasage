"""真内核接入：jupyter_client KernelManager 启动 ipython 内核，iopub 消息映射到 Msg 四类。

设计取舍（Phase A DoD 要求写入 docstring）：

1. **变量绑定语义**：真内核的 execute_result 只在单元格最后一个表达式语句上产生，
   且 content 里只有 data（text/plain repr），没有「变量名 → 值」绑定——而
   TrustedValues.register_from 需要结构化的 (variable, value)。本模块的做法：
   - 执行前用 ast 解析出顶层赋值目标名，作为 `user_expressions={name: name}`
     随 execute 请求一并发给内核；
   - 内核在 shell 通道的 execute_reply.user_expressions 里逐名回传结构化求值结果，
     本模块据此合成 Msg("execute_result", {"variable": name, "value": float})。
   - 未命名表达式值（裸 `1+1` 的 execute_result）**刻意不入可信集**：没有变量绑定
     就没有稳定身份，与 FakeKernel 口径一致。
2. **error 断 cell 对齐**：真内核单元格内异常天然中止后续语句；但 error 状态下
   user_expressions 不再回传（execute_reply.status='error'）→ 错误前已绑定的变量会丢。
   为与 FakeKernel（错误前行已入可信集）对齐，error 路径补发一次只含
   user_expressions 的最小 execute 轮询取回错误前绑定。后续语句未执行这一点不变。
3. **超时链**：单 cell 超时 → interrupt_kernel() → 宽限期内仍未 idle → kill 并重启内核。
   重启后命名空间清空；checkpoint 恢复不在 scope，Session 视为已失效（raise RuntimeError，
   由调用方重建 Session）。此语义是显式取舍：可信集宁缺毋滥，不恢复到半新半旧状态。
4. **display_data 多模态**：映射为 Msg("display_data")，永不进可信集；若出现第五类
   iopub 消息（如 execute_input），直接忽略而非新增类型——只要不是 execute_result
   就不可能污染可信集，由测试钉死。

依赖为 optional extra：pip install datasage[kernel]（jupyter_client + ipykernel）。
"""

from __future__ import annotations

import ast
import queue
import re
import time

from .kernel_capture import Msg

DEFAULT_TIMEOUT_S = 30.0
_INTERRUPT_GRACE_S = 5.0
_READY_TIMEOUT_S = 60.0

_NP_WRAPPED_RE = re.compile(r"^np\.(?:float(?:16|32|64)|int(?:8|16|32|64))\((.*)\)$")


def assigned_names(code: str) -> list[str]:
    """顶层 Assign 目标名（仅 Name 目标；AugAssign/Tuple 解包不支持，保守略过）。"""
    names: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return names
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    names.append(tgt.id)
    return names


def parse_float_repr(text: str) -> float | None:
    """'1250000' / 'np.float64(3.14)' / '0.034' → float；不可解析返回 None。

    text/plain 是 repr：字符串变量的 repr 带引号、list/dict 等 → None（不入可信集，
    TrustedValues 只收 float，协议零改动）。
    """
    s = text.strip()
    m = _NP_WRAPPED_RE.match(s)
    if m:
        s = m.group(1).strip()
    try:
        return float(s)
    except ValueError:
        return None


class RealKernel:
    """jupyter_client 真内核：execute(code) -> list[Msg]，接口与 FakeKernel 对齐。"""

    def __init__(self, kernel_name: str = "python3") -> None:
        from jupyter_client.manager import KernelManager

        self._km = KernelManager(kernel_name=kernel_name)
        self._km.start_kernel()
        self._kc = self._km.client()
        self._kc.start_channels()
        try:
            self._kc.wait_for_ready(timeout=_READY_TIMEOUT_S)
        except Exception:
            self.shutdown()
            raise
        self.namespace: dict[str, float] = {}
        self.execution_count = 0

    # ---- 主路径 -----------------------------------------------------------

    def execute(self, code: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> list[Msg]:
        self.execution_count += 1
        names = assigned_names(code)
        msg_id = self._kc.execute(code, user_expressions={n: n for n in names})
        msgs, errored = self._pump_iopub(msg_id, timeout_s)
        if errored:
            msgs.extend(self._recover_pre_error_bindings(names))
        else:
            reply = self._get_shell_reply(msg_id)
            msgs.extend(self._bindings_from_reply(reply, names))
        return msgs

    def shutdown(self) -> None:
        try:
            self._kc.stop_channels()
        except Exception:
            pass
        if self._km.is_alive():
            self._km.shutdown_kernel(now=True)

    # ---- iopub 泵与超时链 --------------------------------------------------

    def _pump_iopub(self, msg_id: str, timeout_s: float) -> tuple[list[Msg], bool]:
        """收集 iopub 直到 idle；超时走 interrupt → kill 重启链。"""
        msgs: list[Msg] = []
        errored = False
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._timeout_chain()
                raise RuntimeError(
                    "kernel cell 超时且 interrupt 无效，已重启内核："
                    "命名空间已清空，请重建 Session（checkpoint 恢复不在 scope）"
                )
            try:
                m = self._kc.get_iopub_msg(timeout=remaining)
            except (queue.Empty, KeyError):
                continue
            if m.get("parent_header", {}).get("msg_id") != msg_id:
                continue                      # 其他 parent（如内核心跳）的消息不收
            mtype, content = m["msg_type"], m["content"]
            if mtype == "status":
                if content.get("execution_state") == "idle":
                    return msgs, errored
            elif mtype == "stream":
                msgs.append(Msg("stream", {"text": content.get("text", "")}))
            elif mtype == "error":
                msgs.append(Msg("error", {
                    "ename": content.get("ename", "Error"),
                    "evalue": content.get("evalue", ""),
                    "traceback": content.get("traceback", []),
                }))
                # 异常中止 cell：后续语句不会执行；但必须继续泵到 idle——
                # 内核忙窗口内到达的 execute 请求会被 ipykernel 标记 aborted，
                # 错误前绑定的恢复轮询必须等 idle 后再发。
                errored = True
            elif mtype == "display_data":
                data = content.get("data", {})
                mime = next(iter(data), "text/plain")
                msgs.append(Msg("display_data",
                                {"format": mime, "data": str(data.get(mime, ""))[:200]}))
            # 其余类型（execute_input/execute_result/debug 等）：显式忽略。
            # 未命名 execute_result 不入可信集见模块 docstring 取舍 1。

    def _timeout_chain(self) -> None:
        """单 cell 超时 → interrupt → 宽限期仍无响应 → kill + 重启。"""
        try:
            self._km.interrupt_kernel()
            deadline = time.monotonic() + _INTERRUPT_GRACE_S
            while time.monotonic() < deadline:
                try:
                    m = self._kc.get_iopub_msg(timeout=0.2)
                except (queue.Empty, KeyError):
                    continue
                if (m["msg_type"] == "status"
                        and m["content"].get("execution_state") == "idle"):
                    return
            self._km.shutdown_kernel(now=True)
            self._km.start_kernel()
            self._kc.stop_channels()
            self._kc = self._km.client()
            self._kc.start_channels()
            self._kc.wait_for_ready(timeout=_READY_TIMEOUT_S)
            self.namespace.clear()
        except Exception:
            raise RuntimeError("kernel 超时处理链失败，内核状态未知") from None

    # ---- 变量绑定回收 ------------------------------------------------------

    def _get_shell_reply(self, msg_id: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                r = self._kc.get_shell_msg(timeout=0.2)
            except (queue.Empty, KeyError):
                continue
            if r.get("parent_header", {}).get("msg_id") == msg_id:
                return r["content"]
        raise RuntimeError("execute_reply 超时")

    def _recover_pre_error_bindings(self, names: list[str]) -> list[Msg]:
        """error 后补一次纯 user_expressions 最小执行，取回错误前已绑定变量。

        若内核已被异常杀死（如 os._exit），本次轮询失败则放弃恢复——宁可少登记，
        不虚构可信值。
        """
        if not names or not self._km.is_alive():
            return []
        try:
            poll_id = self._kc.execute("pass", user_expressions={n: n for n in names})
            reply = self._get_shell_reply(poll_id)
            return self._bindings_from_reply(reply, names)
        except RuntimeError:
            return []

    def _bindings_from_reply(self, reply_content: dict,
                             names: list[str]) -> list[Msg]:
        exprs = reply_content.get("user_expressions", {})
        out: list[Msg] = []
        for name in names:                    # 按赋值出现顺序，保证消息序确定性
            rep = exprs.get(name)
            if not rep or rep.get("status") != "ok":
                continue                       # 未定义名 / 求值出错 → 不登记
            val = parse_float_repr(rep.get("data", {}).get("text/plain", ""))
            if val is None:
                continue                       # 非数值（字符串/list 等）不入可信集
            self.namespace[name] = val
            out.append(Msg("execute_result", {"variable": name, "value": val}))
        return out
