"""Conservative local Python bindings for the public CV registry.

Only imports from the declared workspace CV package and straight-line local
result/port aliases are resolved. Unknown calls, branches and shadowing erase
bindings; arbitrary strings and similarly named functions are never links.
"""
from __future__ import annotations

import ast

from .contracts import CodeAnchor, CodeLink, ObjectNode, SourceRange, text_digest


def python_links(text: str, path: str, aliases: dict[str, ObjectNode | None]) -> tuple[CodeLink, ...]:
    tree = ast.parse(text, filename=path)
    lines = text.splitlines()
    digest = text_digest(text)
    result = {}

    def span(node):
        def column(line, offset):
            prefix = lines[line - 1].encode("utf-8")[:offset].decode("utf-8")
            return len(prefix.encode("utf-16-le")) // 2 + 1
        return SourceRange(node.lineno, column(node.lineno, node.col_offset),
                           node.end_lineno, column(node.end_lineno, node.end_col_offset))

    def link(node, alias, role):
        target = aliases.get(alias)
        if target:
            anchor = CodeAnchor(path, span(node), digest, (ast.get_source_segment(text, node) or "")[:8192])
            item = CodeLink(target.ref, anchor, role, "python_ast")
            result[item.key] = item

    def written(node):
        names = set()
        class Bindings(ast.NodeVisitor):
            def visit_Name(self, value):
                if isinstance(value.ctx, (ast.Store, ast.Del)):
                    names.add(value.id)
            def visit_FunctionDef(self, value):
                names.add(value.name)
            visit_AsyncFunctionDef = visit_FunctionDef
            def visit_ClassDef(self, value):
                names.add(value.name)
            def visit_Import(self, value):
                names.update(item.asname or item.name.split(".")[0] for item in value.names)
            def visit_ImportFrom(self, value):
                names.update(item.asname or item.name for item in value.names)
            def visit_Lambda(self, value):
                pass
        visitor = Bindings()
        visitor.visit(node)
        return names

    def mutation_roots(node):
        """Names whose bound object may be changed by an assignment target."""
        roots = set()

        def root(target):
            while isinstance(target, (ast.Attribute, ast.Subscript)):
                target = target.value
            if isinstance(target, ast.Name):
                roots.add(target.id)

        if isinstance(node, (ast.Attribute, ast.Subscript)):
            root(node)

        for target in ast.walk(node):
            if isinstance(target, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = target.targets if isinstance(target, ast.Assign) else (target.target,)
                for item in targets:
                    if isinstance(item, (ast.Attribute, ast.Subscript)):
                        root(item)
            elif isinstance(target, ast.Delete):
                for item in target.targets:
                    if isinstance(item, (ast.Attribute, ast.Subscript)):
                        root(item)
        return roots

    def invalidate(env, names):
        """Drop aliases to values that a write could have mutated."""
        bindings = {env[name] for name in names if name in env}

        def related(candidate, binding):
            if candidate == binding:
                return True
            if binding[0] in {"registry", "module"}:
                return candidate[0] in {"registry", "module", "cv_callable"}
            if binding[0] == "cv_callable":
                return candidate[0] == "cv_callable" and candidate[1] == binding[1]
            if binding[0] in {"result", "ports"}:
                return candidate[0] in {"result", "ports"} and candidate[1] == binding[1]
            return False

        for name, binding in tuple(env.items()):
            if name in names or any(related(binding, changed) for changed in bindings):
                env.pop(name, None)

    def scalar(node, env):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and env.get(node.id, (None,))[0] == "string":
            return env[node.id][1]
        return None

    def value(node, env, *, emit=True):
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return ("string", node.value)
        if (isinstance(node, ast.Attribute) and value(node.value, env, emit=emit) == ("module", "cv_methods")
                and node.attr == "CV_METHODS"):
            return ("registry", "")
        if isinstance(node, ast.Subscript):
            owner, key = value(node.value, env, emit=emit), scalar(node.slice, env)
            if owner and owner[0] == "registry" and key and aliases.get(key):
                if emit:
                    link(node, key, "read")
                return ("cv_callable", key)
            if owner and owner[0] == "result" and key == "ports":
                return ("ports", owner[1])
            if owner and owner[0] == "ports" and key:
                alias = f"output:{owner[1].removeprefix('run:')}:{key}"
                if aliases.get(alias):
                    if emit:
                        link(node, alias, "output_use")
                    return ("output", alias)
            if owner and owner[0] == "output" and key == "value":
                if emit:
                    link(node, owner[1], "output_use")
                return owner
        if isinstance(node, ast.Call):
            called = value(node.func, env, emit=emit)
            if called and called[0] == "cv_callable":
                if emit:
                    link(node, called[1], "call")
                return ("result", called[1])
        return None

    def inspect_expr(node, env):
        # No descend into lambdas/comprehensions: their lexical bindings differ.
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return
        if isinstance(node, ast.Call):
            # Evaluate nested calls first. A callee or registry supplied to an
            # unknown nested call can be rebound before the outer call runs.
            def nested_calls(value):
                if isinstance(value, ast.Call):
                    yield value
                    return
                for child in ast.iter_child_nodes(value):
                    yield from nested_calls(child)

            for argument in (*node.args, *(keyword.value for keyword in node.keywords)):
                for call in nested_calls(argument):
                    inspect_expr(call, env)
        resolved = value(node, env)
        if isinstance(node, ast.Call):
            if resolved:
                return
            # Passing a known output/result to an unknown sink is a useful use.
            # Passing the registry or a selected callable is not evidence that it
            # is the delivered CV object, so do not descend into those arguments.
            escaped = set()
            for argument in (node.func, *node.args, *(keyword.value for keyword in node.keywords)):
                binding = value(argument, env, emit=False)
                if binding and binding[0] in {"output", "result"}:
                    link(argument, binding[1], "output_use" if binding[0] == "output" else "read")
                root = argument
                while isinstance(root, (ast.Attribute, ast.Subscript)):
                    root = root.value
                if (isinstance(root, ast.Name) and root.id in env
                        and env[root.id][0] in {"registry", "module", "cv_callable", "result", "ports"}):
                    escaped.add(root.id)
            invalidate(env, escaped)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            binding = env.get(node.id)
            if binding and binding[0] in {"output", "result"}:
                link(node, binding[1], "output_use" if binding[0] == "output" else "read")
            return
        if resolved:
            return
        for child in ast.iter_child_nodes(node):
            inspect_expr(child, env)

    def statements(body, inherited, *, function=False):
        env = dict(inherited)
        for statement in body:
            if isinstance(statement, ast.ImportFrom):
                for item in statement.names:
                    name = item.asname or item.name
                    invalidate(env, {name})
                    if (name not in unsafe and statement.level == 0
                            and statement.module == "cv_methods" and item.name == "CV_METHODS"):
                        env[name] = ("registry", "")
            elif isinstance(statement, ast.Import):
                for item in statement.names:
                    name = item.asname or item.name.split(".")[0]
                    invalidate(env, {name})
                    if name not in unsafe and item.name == "cv_methods":
                        env[name] = ("module", "cv_methods")
            elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local = set()
                for item in statement.body:
                    local.update(written(item))
                args = statement.args
                local.update(arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs])
                local.update(arg.arg for arg in (args.vararg, args.kwarg) if arg is not None)
                # Global/nonlocal mutation makes local static dataflow unknown.
                if not any(isinstance(item, (ast.Global, ast.Nonlocal)) for item in ast.walk(statement)):
                    statements(statement.body, {k: v for k, v in env.items() if k not in local}, function=True)
                env.pop(statement.name, None)
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                expression = statement.value
                if expression is not None:
                    inspect_expr(expression, env)
                binding = value(expression, env) if expression is not None else None
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                for target in targets:
                    invalidate(env, written(target) | mutation_roots(target))
                    if isinstance(target, ast.Name) and binding:
                        env[target.id] = binding
            elif isinstance(statement, (ast.Return, ast.Expr, ast.Raise)):
                inspect_expr(statement, env)
            else:
                # Control flow joins, classes, augmented assignments and deletes
                # invalidate affected names. No speculative branch execution.
                invalidate(env, written(statement) | mutation_roots(statement))
        return env

    # Function globals can be rebound after their definition, before a call.
    # Only module names with one binding are inherited by function analysis.
    binding_counts = {}
    for statement in tree.body:
        for name in written(statement):
            binding_counts[name] = binding_counts.get(name, 0) + 1
    unsafe = {name for name, count in binding_counts.items() if count > 1}
    # A mutation can occur after an import or from a function invoked later.
    # Suppress the original import too instead of assuming source order proves
    # that the public registry identity survives.
    for statement in ast.walk(tree):
        if isinstance(statement, ast.Global):
            unsafe.update(statement.names)
        elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            unsafe.update(mutation_roots(statement))
    statements(tree.body, {})
    return tuple(result.values())
