"""受限分析子集（Phase C）：不可信代码永不直接入内核的架构落点。

单一来源原则：本模块的白名单同时被——
1. FakeKernel（kernel_capture._eval）：替身内核的强制执行层；
2. GroundedAgent（agent.py）：真内核执行前的静态门禁（生成代码先过检查再提交）；
3. 测试：攻击面钉死（import/属性链/open/lambda/循环语句全部拒绝）。

为什么安全（威胁模型边界 c 的落地）：
- 无 Import 节点 → 无法引入 os/sys/subprocess；
- 无 Attribute 节点 → dunder 链逃逸（__class__.__bases__ 等）不可表达，
  也无法调用任何方法（open/read/write 都是名字或属性，前者不在白名单、后者无语法）；
- Call 仅允许白名单内建（sum/len/min/max/round/abs/float/int）且 func 必须是 Name——
  `(lambda: ...)()`、`getattr(x,'f')()` 无从构造；
- 名字解析交由内核命名空间：未定义名 → error 消息（error 断 cell 不变）。
字符串常量允许存在（过滤谓词需要），但字符串只是数据，永远不是可执行对象。
"""

from __future__ import annotations

import ast

ALLOWED_CALLS = frozenset(
    {"sum", "len", "min", "max", "round", "abs", "float", "int"}
)

_ALLOWED_EXPR_NODES = (
    ast.Expression, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
    ast.UnaryOp, ast.USub, ast.UAdd, ast.Load, ast.Store,   # Store: 推导式目标
    ast.Name, ast.Constant,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    ast.BoolOp, ast.And, ast.Or,
    ast.Call, ast.keyword,
    ast.ListComp, ast.GeneratorExp, ast.comprehension,
    ast.Subscript,
)

_ALLOWED_CONST_TYPES = (int, float, str, bool)


def _check_expr(node: ast.AST, violations: list[str]) -> None:
    for nd in ast.walk(node):
        if isinstance(nd, ast.Attribute):
            violations.append(f"禁止属性访问: x.{nd.attr}")
        elif isinstance(nd, ast.Call):
            if not isinstance(nd.func, ast.Name):
                violations.append("仅允许对具名白名单函数的调用")
            elif nd.func.id not in ALLOWED_CALLS:
                violations.append(f"不允许调用: {nd.func.id}")
        elif isinstance(nd, ast.Constant):
            if not isinstance(nd.value, _ALLOWED_CONST_TYPES):
                violations.append(f"不允许的常量类型: {type(nd.value).__name__}")
        elif isinstance(nd, ast.Lambda):
            violations.append("禁止 lambda")
        elif isinstance(nd, ast.JoinedStr):
            violations.append("禁止 f-string")
        elif not isinstance(nd, _ALLOWED_EXPR_NODES):
            violations.append(f"表达式含不允许的语法: {type(nd).__name__}")


def validate_expression(expr_src: str | ast.Expression) -> list[str]:
    """校验单条表达式（FakeKernel._eval 的强制执行入口）。"""
    tree = (ast.parse(expr_src, mode="eval")
            if isinstance(expr_src, str) else expr_src)
    violations: list[str] = []
    _check_expr(tree, violations)
    return violations


def validate_code(code: str) -> list[str]:
    """语句级校验（agent 生成代码进真内核前的门禁）。返回违规列表，空 = 放行。"""
    violations: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"语法错误: {exc}"]
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                violations.append("仅允许单变量赋值")
                continue
            _check_expr(stmt.value, violations)
        elif isinstance(stmt, ast.Expr):
            _check_expr(stmt.value, violations)
        else:
            violations.append(f"不允许的语句类型: {type(stmt).__name__}")
    return violations
