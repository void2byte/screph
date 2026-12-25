"""Extract public declarations without importing application owners or executing code."""
from __future__ import annotations

import ast
from copy import deepcopy
from functools import lru_cache
from importlib.util import resolve_name
from pathlib import Path


class ContractSourceError(ValueError):
    pass


def _literal(node, values):
    if isinstance(node, ast.Name) and node.id in values:
        return values[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _literal(node.left, values) + _literal(node.right, values)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        result = []
        for item in node.elts:
            result.extend(_literal(item.value, values)) if isinstance(item, ast.Starred) else result.append(_literal(item, values))
        return result
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"list", "tuple", "sorted"} and len(node.args) == 1:
        value = list(_literal(node.args[0], values))
        return sorted(value) if node.func.id == "sorted" else value
    return ast.literal_eval(node)


def _signature(node):
    args = deepcopy(node.args)
    for values in (args.defaults, args.kw_defaults):
        for index, value in enumerate(values):
            if value is not None and _declaration_expression(value).startswith("<computed expression;"):
                values[index] = ast.Name(id="OMITTED_COMPUTED_DEFAULT", ctx=ast.Load())
    result = f"{node.name}({ast.unparse(args)})"
    if node.returns:
        result += " -> " + ast.unparse(node.returns)
    return ("async " if isinstance(node, ast.AsyncFunctionDef) else "") + result


def _declaration_expression(node):
    """Keep declarative defaults/types; never publish callable/comprehension bodies."""
    executable = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.NamedExpr)
    if any(isinstance(child, executable) for child in ast.walk(node)):
        return "<computed expression; omitted from contract>"
    return ast.unparse(node)


def _describe(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {"kind": "function", "signature": _signature(node), "documentation": ast.get_docstring(node) or ""}
    if isinstance(node, ast.ClassDef):
        methods, fields = [], []
        for member in node.body:
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if member.name.startswith("_") and member.name not in {"__init__", "__enter__", "__exit__", "__call__"}:
                    continue
                methods.append({"signature": _signature(member),
                    "decorators": [_declaration_expression(item) for item in member.decorator_list],
                    "documentation": ast.get_docstring(member) or ""})
            elif isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name) and not member.target.id.startswith("_"):
                fields.append({"name": member.target.id, "type": ast.unparse(member.annotation),
                    "default": _declaration_expression(member.value) if member.value else None})
            elif isinstance(member, ast.Assign):
                for target in member.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        fields.append({"name": target.id, "declaration": _declaration_expression(member.value)})
        decorators = [_declaration_expression(item) for item in node.decorator_list]
        dataclass = any(
            (item.func if isinstance(item, ast.Call) else item).id == "dataclass"
            for item in node.decorator_list
            if isinstance(item.func if isinstance(item, ast.Call) else item, ast.Name)
        )
        constructor_kind = "explicit" if any(method["signature"].startswith("__init__(") for method in methods) else (
            "dataclass_declaration" if dataclass else "inherited_or_implicit")
        return {"kind": "class", "bases": [ast.unparse(item) for item in node.bases],
                "decorators": decorators, "constructor_kind": constructor_kind,
                "documentation": ast.get_docstring(node) or "", "fields": fields, "methods": methods}
    return {"kind": "value_or_type_alias", "declaration": _declaration_expression(node)}


def _finite_lazy_imports(node, package):
    """Resolve only literal name branches ending in an imported symbol return."""
    if not isinstance(node, ast.FunctionDef) or node.name != "__getattr__" or len(node.args.args) != 1:
        return {}
    parameter = node.args.args[0].arg
    result = {}
    pending = list(node.body)
    while pending:
        branch = pending.pop(0)
        if not isinstance(branch, ast.If):
            continue
        pending.extend(branch.orelse)
        test = branch.test
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and len(branch.body) == 2):
            continue
        imported, returned = branch.body
        if not (isinstance(imported, ast.ImportFrom) and imported.module and isinstance(returned, ast.Return)):
            continue
        target = resolve_name("." * imported.level + imported.module, package) if imported.level else imported.module
        aliases = {alias.asname or alias.name: (target, alias.name) for alias in imported.names}
        left, right = test.left, test.comparators[0]
        if isinstance(test.ops[0], ast.In) and isinstance(left, ast.Name) and left.id == parameter:
            try:
                allowed = ast.literal_eval(right)
            except (ValueError, TypeError):
                continue
            value = returned.value
            if not (isinstance(allowed, (set, tuple, list)) and isinstance(value, ast.Subscript)
                    and isinstance(value.slice, ast.Name) and value.slice.id == parameter
                    and isinstance(value.value, ast.Dict)):
                continue
            for key, symbol in zip(value.value.keys, value.value.values):
                if (isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value in allowed
                        and isinstance(symbol, ast.Name) and symbol.id in aliases):
                    result[key.value] = aliases[symbol.id]
            continue
        if not isinstance(test.ops[0], ast.Eq):
            continue
        if isinstance(right, ast.Name):
            left, right = right, left
        if not (isinstance(left, ast.Name) and left.id == parameter and isinstance(right, ast.Constant)
                and isinstance(right.value, str) and isinstance(returned.value, ast.Name)):
            continue
        if returned.value.id in aliases:
            result[right.value] = aliases[returned.value.id]
    return result


class ApiInventory:
    def __init__(self, root: Path):
        self.root = root.resolve()

    @lru_cache(maxsize=None)
    def module(self, name):
        if not all(part.isidentifier() for part in name.split(".")):
            raise ContractSourceError(f"Invalid module: {name}")
        stem = self.root.joinpath(*name.split("."))
        path = stem.with_suffix(".py")
        is_package = False
        if not path.is_file():
            path = stem / "__init__.py"
            is_package = True
        if not path.is_file():
            raise ContractSourceError(f"Missing source module: {name}")
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        package = name if is_package else name.rpartition(".")[0]
        values, imports, definitions, assignments = {}, {}, {}, {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                target = resolve_name("." * node.level + node.module, package) if node.level else node.module
                for alias in node.names:
                    imports[alias.asname or alias.name] = (target, alias.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                definitions[node.name] = node
                imports.update(_finite_lazy_imports(node, package))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if not isinstance(target, ast.Name) or node.value is None:
                        continue
                    assignments[target.id] = node.value
                    try:
                        values[target.id] = _literal(node.value, values)
                    except (ValueError, TypeError, KeyError):
                        pass
        return {"package": package, "values": values, "imports": imports,
                "definitions": definitions, "assignments": assignments}

    def names(self, module, selector):
        if isinstance(selector, list):
            names = selector
        else:
            value = self.module(module)["values"].get(selector)
            if not isinstance(value, (dict, list, tuple)):
                raise ContractSourceError(f"Unresolvable finite selector: {module}:{selector}")
            names = list(value)
        if not names or any(not isinstance(name, str) or not name.isidentifier() for name in names):
            raise ContractSourceError(f"Invalid or empty public names in {module}")
        return sorted(set(names))

    def resolve(self, module, name, seen=()):
        identity = (module, name)
        if identity in seen:
            raise ContractSourceError(f"Cyclic public alias: {identity}")
        data = self.module(module)
        if name in data["definitions"]:
            return _describe(data["definitions"][name])
        exports = data["values"].get("_EXPORTS", {})
        target = exports.get(name) if isinstance(exports, dict) else None
        if target:
            module_name, symbol = target
            module_name = resolve_name(module_name, data["package"]) if module_name.startswith(".") else module_name
            return self.resolve(module_name, symbol, (*seen, identity))
        if name in data["imports"]:
            target_module, symbol = data["imports"][name]
            return self.resolve(target_module, symbol, (*seen, identity))
        if name in data["assignments"]:
            node = data["assignments"][name]
            if isinstance(node, ast.Name) and node.id != name:
                return self.resolve(module, node.id, (*seen, identity))
            return _describe(node)
        raise ContractSourceError(f"Declared public symbol not found: {module}.{name}")

    def build(self, contracts):
        records = []
        for contract in contracts:
            for export in contract.get("python_exports", []):
                module = export["module"]
                for name in self.names(module, export["selector"]):
                    records.append({"contract": contract["id"], "module": module, "name": name,
                        "import": f"from {module} import {name}", "audience": export["audience"],
                        **self.resolve(module, name)})
        return {"format": "screph.cdk.python-declarations.v1",
                "semantics": "Static declarations only; library imports do not grant access to live application owners",
                "symbols": records}
