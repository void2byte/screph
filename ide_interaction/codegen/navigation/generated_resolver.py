"""Conservatively relocate links in the generated ``main.py`` template.

The resolver proves the producer's loader/table/loop data flow from syntax
alone. It never imports or executes project code. Any extra binding, mutation,
escape, or identity ambiguity makes the whole generated map unsupported.
"""
from __future__ import annotations

import ast
from collections.abc import Mapping

from .contracts import CodeAnchor, CodeLink, ObjectNode, SourceRange, text_digest


_PROTECTED_NAMES = frozenset(
    {"Path", "load_project_elements", "open_project_window_binding", "window_binding", "str", "PROJECT_PATH", "TARGETS"}
)


def _ast_equal(left: ast.AST, right: ast.AST) -> bool:
    return ast.dump(left, include_attributes=False) == ast.dump(
        right, include_attributes=False
    )


def _import_bindings(tree: ast.AST) -> list[tuple[str, str, str]]:
    bindings: list[tuple[str, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = "." * int(node.level) + str(node.module or "")
            for item in node.names:
                if item.name == "*":
                    bindings.append(("*", module, item.name))
                else:
                    bindings.append((item.asname or item.name, module, item.name))
        elif isinstance(node, ast.Import):
            for item in node.names:
                bindings.append(
                    (item.asname or item.name.split(".", 1)[0], item.name, "")
                )
    return bindings


def _named_bindings(tree: ast.AST) -> list[tuple[str, ast.AST]]:
    bindings: list[tuple[str, ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bindings.append((node.id, node))
        elif isinstance(node, ast.arg):
            bindings.append((node.arg, node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings.append((node.name, node))
        elif isinstance(node, ast.ExceptHandler) and isinstance(node.name, str):
            bindings.append((node.name, node))
        elif isinstance(node, ast.MatchAs) and node.name:
            bindings.append((node.name, node))
        elif isinstance(node, ast.MatchStar) and node.name:
            bindings.append((node.name, node))
        elif isinstance(node, ast.ImportFrom):
            bindings.extend((item.asname or item.name, item) for item in node.names)
        elif isinstance(node, ast.Import):
            bindings.extend(
                (item.asname or item.name.split(".", 1)[0], item)
                for item in node.names
            )
    return bindings


def _loads(tree: ast.AST, name: str) -> list[ast.Name]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and node.id == name
    ]


def _manifest_targets(
    manifest: Mapping[str, object], aliases: Mapping[str, ObjectNode | None]
) -> dict[str, ObjectNode] | None:
    project_id = manifest.get("project_id")
    if not isinstance(project_id, str) or not project_id:
        return None
    project_file = manifest.get("project_file")
    if (
        not isinstance(project_file, str)
        or not project_file
        or "/" in project_file
        or "\\" in project_file
        or project_file in {".", ".."}
    ):
        return None
    raw_anchors = manifest.get("anchors")
    if not isinstance(raw_anchors, list):
        return None
    targets: dict[str, ObjectNode] = {}
    roles: dict[str, list[str]] = {}
    for raw in raw_anchors:
        if not isinstance(raw, Mapping):
            return None
        alias = raw.get("entity_ref")
        role = raw.get("role")
        element_uuid = raw.get("element_uuid")
        if (
            not isinstance(alias, str)
            or not alias.startswith("gui_elements:")
            or role not in {"definition", "read"}
            or not isinstance(element_uuid, str)
            or not element_uuid
        ):
            return None
        node = aliases.get(alias)
        if (
            node is None
            or node.ref.project_id != project_id
            or node.ref.object_id != element_uuid
        ):
            return None
        identity = alias.removeprefix("gui_elements:")
        if not identity or (identity in targets and targets[identity].key != node.key):
            return None
        targets[identity] = node
        roles.setdefault(identity, []).append(str(role))
    if not targets or any(
        sorted(value) != ["definition", "read"] for value in roles.values()
    ):
        return None
    return targets


def _only_load(name: str, tree: ast.AST, expected: ast.AST) -> bool:
    loads = _loads(tree, name)
    return len(loads) == 1 and loads[0] is expected


def _source_range(text_lines: list[str], node: ast.AST) -> SourceRange:
    def position(line_number: int, byte_offset: int) -> tuple[int, int]:
        prefix = text_lines[line_number - 1].encode("utf-8")[:byte_offset]
        characters = prefix.decode("utf-8")
        return line_number, len(characters.encode("utf-16-le")) // 2 + 1

    return SourceRange(
        *position(node.lineno, node.col_offset),
        *position(node.end_lineno, node.end_col_offset),
    )


def generated_main_links(text, path, manifest, aliases):
    """Return links only when the exact generated identity flow is provable."""

    tree = ast.parse(text, filename=path)
    if not isinstance(manifest, Mapping) or not isinstance(aliases, Mapping):
        return ()
    targets = _manifest_targets(manifest, aliases)
    if not targets:
        return ()
    project_file = manifest["project_file"]

    imports = _import_bindings(tree)
    if any(bound == "*" for bound, _module, _name in imports):
        return ()
    for protected in ("Path", "load_project_elements", "open_project_window_binding", "str"):
        matching = [row for row in imports if row[0] == protected]
        expected = (
            (protected, "pathlib", "Path")
            if protected == "Path"
            else (
                (protected, "automation_runtime", protected)
                if protected in {"load_project_elements", "open_project_window_binding"}
                else None
            )
        )
        if protected == "str":
            if matching:
                return ()
        elif matching != [expected]:
            return ()

    bindings = _named_bindings(tree)
    if any(
        isinstance(node, (ast.Global, ast.Nonlocal))
        and any(name in _PROTECTED_NAMES for name in node.names)
        for node in ast.walk(tree)
    ):
        return ()
    # Required imports were checked above; every other binding of their names
    # is forbidden. Import aliases still count in the flow-local checks below.
    if any(
        name in {"Path", "load_project_elements", "open_project_window_binding", "str"}
        and not isinstance(node, ast.alias)
        for name, node in bindings
    ):
        return ()

    module_assignments: dict[str, list[tuple[ast.Assign, ast.Name]]] = {
        "PROJECT_PATH": [],
        "TARGETS": [],
    }
    for statement in tree.body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        target = statement.targets[0]
        if isinstance(target, ast.Name) and target.id in module_assignments:
            module_assignments[target.id].append((statement, target))
    if any(len(rows) != 1 for rows in module_assignments.values()):
        return ()
    project_assignment, project_store = module_assignments["PROJECT_PATH"][0]
    targets_assignment, targets_store = module_assignments["TARGETS"][0]
    if [node for name, node in bindings if name == "PROJECT_PATH"] != [project_store]:
        return ()
    if [node for name, node in bindings if name == "TARGETS"] != [targets_store]:
        return ()

    expected_path = ast.parse(
        f"Path(__file__).with_name({project_file!r})", mode="eval"
    ).body
    if not _ast_equal(project_assignment.value, expected_path):
        return ()
    path_load = project_assignment.value.func.value.func
    if not isinstance(path_load, ast.Name) or not _only_load("Path", tree, path_load):
        return ()

    target_list = targets_assignment.value
    if not isinstance(target_list, (ast.List, ast.Tuple)):
        return ()
    rows: dict[str, ast.AST] = {}
    for item in target_list.elts:
        if not isinstance(item, (ast.Tuple, ast.List)) or len(item.elts) != 2:
            return ()
        identity_node, label_node = item.elts
        if (
            not isinstance(identity_node, ast.Constant)
            or not isinstance(identity_node.value, str)
            or not isinstance(label_node, ast.Constant)
            or not isinstance(label_node.value, str)
            or identity_node.value in rows
        ):
            return ()
        rows[identity_node.value] = item
    if set(rows) != set(targets):
        return ()

    run_functions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_automation"
    ]
    if len(run_functions) != 1:
        return ()
    function = run_functions[0]
    if (
        function.decorator_list
        or function.args.posonlyargs
        or function.args.args
        or function.args.kwonlyargs
        or function.args.vararg
        or function.args.kwarg
    ):
        return ()

    scopes = [node for node in function.body if isinstance(node, ast.With)]
    if len(scopes) != 1 or len(scopes[0].items) != 1:
        return ()
    scope = scopes[0]
    item = scope.items[0]
    expected_context = ast.parse("open_project_window_binding(PROJECT_PATH)", mode="eval").body
    if (not _ast_equal(item.context_expr, expected_context)
            or not isinstance(item.optional_vars, ast.Name)
            or item.optional_vars.id != "window_binding"):
        return ()
    expected_table = ast.parse(
        "{str(item.id): item for item in load_project_elements(PROJECT_PATH, window_binding=window_binding)}",
        mode="eval",
    ).body
    tables = [
        node
        for node in scope.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "elements"
        and _ast_equal(node.value, expected_table)
    ]
    loops = [
        node
        for node in scope.body
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Name)
        and node.iter.id == "TARGETS"
        and isinstance(node.target, (ast.Tuple, ast.List))
        and len(node.target.elts) == 2
        and all(isinstance(item, ast.Name) for item in node.target.elts)
        and [item.id for item in node.target.elts] == ["target_id", "name"]
    ]
    if len(tables) != 1 or len(loops) != 1:
        return ()
    table = tables[0]
    loop = loops[0]
    if scope.body.index(table) >= scope.body.index(loop):
        return ()

    get_calls = [
        node
        for node in ast.walk(loop)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "elements"
        and len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "target_id"
    ]
    if len(get_calls) != 1:
        return ()
    get_call = get_calls[0]

    table_expression = table.value
    generator = table_expression.generators[0]
    loader_call = generator.iter
    str_call = table_expression.key
    project_load = loader_call.args[0]
    binding_load = loader_call.keywords[0].value
    binding_store = item.optional_vars
    context_call = item.context_expr
    targets_load = loop.iter
    item_store = generator.target
    item_id_load = table_expression.key.args[0].value
    item_value_load = table_expression.value
    elements_store = table.targets[0]
    elements_load = get_call.func.value
    target_store = loop.target.elts[0]
    target_load = get_call.args[0]

    required_single_loads = (
        ("load_project_elements", loader_call.func),
        ("open_project_window_binding", context_call.func),
        ("window_binding", binding_load),
        ("str", str_call.func),
        ("TARGETS", targets_load),
        ("elements", elements_load),
        ("target_id", target_load),
    )
    if any(
        not isinstance(expected, ast.Name) or not _only_load(name, tree, expected)
        for name, expected in required_single_loads
    ):
        return ()
    if {id(node) for node in _loads(tree, "PROJECT_PATH")} != {
        id(project_load), id(context_call.args[0]),
    }:
        return ()
    item_loads = _loads(tree, "item")
    if len(item_loads) != 2 or set(map(id, item_loads)) != {
        id(item_id_load),
        id(item_value_load),
    }:
        return ()
    expected_bindings = {
        "elements": {id(elements_store)},
        "target_id": {id(target_store)},
        "item": {id(item_store)},
        "window_binding": {id(binding_store)},
    }
    for name, expected_ids in expected_bindings.items():
        actual_ids = {id(node) for bound, node in bindings if bound == name}
        if actual_ids != expected_ids:
            return ()

    digest = text_digest(text)
    lines = text.splitlines()
    found: list[CodeLink] = []
    for identity, target in targets.items():
        for anchor_node, role in ((rows[identity], "definition"), (get_call, "read")):
            span = _source_range(lines, anchor_node)
            found.append(
                CodeLink(
                    target.ref,
                    CodeAnchor(
                        path,
                        span,
                        digest,
                        ast.get_source_segment(text, anchor_node) or "",
                    ),
                    role,
                    "python_ast",
                )
            )
    return tuple(found)
