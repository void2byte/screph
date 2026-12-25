"""Reject production imports that hide concrete modules behind lazy facades.

Python resolves ``from package import Symbol`` through a package-level
``__getattr__`` at runtime. Static packagers cannot reliably infer the module
stored in a custom export map, so first-party production code must import that
module directly. Lazy package exports remain available as the public API for
generated projects and external callers.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


FORMAT = "screph-lazy-public-import-audit-v1"
PRODUCTION_SOURCE_PATHS = (
    "ai_agent",
    "application_test_lab",
    "auth",
    "auth_core",
    "automation_runtime",
    "capability_registry",
    "data_privacy_center",
    "gui",
    "ide_interaction",
    "learning_data",
    "learning_workspace",
    "llm",
    "ops_center",
    "optional_features",
    "project_core",
    "runtime",
    "schemas",
    "screen_selector",
    "selection_semantics",
    "selection_vision_context",
    "settings_core",
    "settings_modules",
    "training_experiments",
    "ui_common",
    "utils",
    "vision",
    "visual_authoring",
    "visual_workbench",
    "voice_control",
    "input_emulation_lab.py",
    "logging_config.py",
    "main.py",
    "pro_agent_main.py",
    "screph_version.py",
    "secrets_config.py",
    "translation_manager.py",
    "windows_native_input_lab.py",
)
EXCLUDED_DIRECTORY_NAMES = {
    ".git",
    ".build",
    ".python",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "docs",
    "installer",
    "main.dist",
    "node_modules",
    "scripts",
    "tests",
    "third_party_notices",
    "tools",
}


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    package: str
    symbols: tuple[str, ...]


def _python_files(root: Path, source_paths: tuple[str, ...]) -> list[Path]:
    files: list[Path] = []
    excluded = {value.casefold() for value in EXCLUDED_DIRECTORY_NAMES}
    for relative in source_paths:
        source = root / relative
        if source.is_file():
            if source.suffix == ".py":
                files.append(source)
            continue
        if not source.is_dir():
            continue
        for current, directories, names in os.walk(source, topdown=True):
            directories[:] = sorted(
                name
                for name in directories
                if name.casefold() not in excluded and not name.endswith(".dist")
            )
            files.extend(
                Path(current) / name
                for name in sorted(names)
                if name.endswith(".py")
            )
    return sorted(set(files))


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def _export_names(node: ast.expr) -> set[str]:
    """Read export keys without importing the package or evaluating its values."""
    if isinstance(node, ast.Dict):
        names: set[str] = set()
        for key, value in zip(node.keys, node.values):
            if key is None:
                names.update(_export_names(value))
            elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                names.add(key.value)
            else:
                raise ValueError("Lazy export keys must be literal strings")
        return names
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "dict"
        and node.func.attr == "fromkeys"
        and node.args
    ):
        keys = ast.literal_eval(node.args[0])
        if isinstance(keys, (tuple, list, set)) and all(isinstance(key, str) for key in keys):
            return set(keys)
    raise ValueError("Lazy export map must use a literal dictionary or dict.fromkeys")


def _lazy_exports(tree: ast.Module) -> set[str]:
    getter = next(
        (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "__getattr__"
        ),
        None,
    )
    if getter is None:
        return set()
    # Follow the map used by the getter instead of depending on its spelling.
    map_names = set()
    for node in ast.walk(getter):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            map_names.add(node.value.id)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
        ):
            map_names.add(node.func.value.id)
    exports: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(
            isinstance(target, ast.Name) and target.id in map_names
            for target in targets
        ):
            continue
        if node.value is not None:
            exports.update(_export_names(node.value))
    return exports


def _resolved_import_package(path: Path, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    package_parts = list(path.parent.parts)
    keep = max(0, len(package_parts) - node.level + 1)
    parts = package_parts[:keep]
    if node.module:
        parts.extend(node.module.split("."))
    return ".".join(parts)


def audit(
    root: Path,
    *,
    source_paths: tuple[str, ...] = PRODUCTION_SOURCE_PATHS,
) -> dict[str, object]:
    root = root.resolve()
    files = _python_files(root, source_paths)
    trees: dict[Path, ast.Module] = {}
    parse_errors: list[dict[str, object]] = []
    for path in files:
        try:
            trees[path] = _parse(path)
        except (OSError, SyntaxError, UnicodeError) as exc:
            parse_errors.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "error": str(exc),
                }
            )

    lazy_packages: dict[str, set[str]] = {}
    for path, tree in trees.items():
        if path.name != "__init__.py":
            continue
        try:
            exports = _lazy_exports(tree)
        except (TypeError, ValueError) as exc:
            parse_errors.append(
                {"path": path.relative_to(root).as_posix(), "error": str(exc)}
            )
            continue
        if exports:
            package = ".".join(path.parent.relative_to(root).parts)
            lazy_packages[package] = exports

    violations: list[Violation] = []
    for path, tree in trees.items():
        relative_path = path.relative_to(root)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            package = _resolved_import_package(relative_path, node)
            exports = lazy_packages.get(package)
            if not exports:
                continue
            symbols = tuple(sorted(
                alias.name for alias in node.names if alias.name == "*" or alias.name in exports
            ))
            if symbols:
                violations.append(
                    Violation(
                        path=relative_path.as_posix(),
                        line=node.lineno,
                        package=package,
                        symbols=symbols,
                    )
                )

    violations.sort(key=lambda item: (item.path.casefold(), item.line, item.package))
    return {
        "format": FORMAT,
        "status": "pass" if not parse_errors and not violations else "fail",
        "scanned_python_files": len(files),
        "lazy_packages": sorted(lazy_packages),
        "parse_errors": parse_errors,
        "violations": [asdict(item) for item in violations],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--source",
        action="append",
        dest="sources",
        help="Production source path relative to --root; may be repeated.",
    )
    args = parser.parse_args()
    payload = audit(
        args.root,
        source_paths=tuple(args.sources) if args.sources else PRODUCTION_SOURCE_PATHS,
    )
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(encoded + "\n", encoding="utf-8")
    if payload["status"] == "pass":
        print(
            "Lazy public import audit passed: "
            f"{payload['scanned_python_files']} Python files, "
            f"{len(payload['lazy_packages'])} lazy packages."
        )
        return 0
    print(encoded)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
