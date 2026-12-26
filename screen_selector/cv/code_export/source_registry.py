"""Closed first-party registry for exact source or installed native dependencies.

AST is used only to select a finite function/helper closure and its imports.
No callable inspection, arbitrary module import, expression evaluation or rewriting
of numerical code is involved. Native exports use the validated payload and its
source digests without reopening implementation sources.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import re

from .contracts import CVCodeError, MAX_SOURCE_BYTES, MAX_NATIVE_DEPENDENCY_BYTES, digest


@dataclass(frozen=True)
class OperationBinding:
    module: str
    function: str
    adapter: str = "result"
    builds_output_image: bool = False


OPERATIONS = {
    "preprocess_grayscale": OperationBinding("preprocess", "to_grayscale_image", "image"),
    "preprocess_brightness_contrast": OperationBinding("preprocess", "adjust_brightness_contrast", "image"),
    "preprocess_gamma": OperationBinding("preprocess", "apply_gamma", "image"),
    "preprocess_gaussian_blur": OperationBinding("preprocess", "gaussian_blur", "image"),
    "preprocess_median_blur": OperationBinding("preprocess", "median_blur", "image"),
    "preprocess_clahe": OperationBinding("preprocess", "apply_clahe", "image"),
    "adaptive_threshold": OperationBinding("frame_operations", "adaptive_threshold", builds_output_image=True),
    "hsv_mask": OperationBinding("frame_operations", "hsv_mask", builds_output_image=True),
    "canny": OperationBinding("frame_operations", "canny", builds_output_image=True),
    "contours_detect": OperationBinding("frame_operations", "detect_contours", "detect_contours"),
    "extract_contours": OperationBinding("frame_operations", "contours_from_input", "extract_contours"),
    "morph": OperationBinding("mask_ops", "apply_morph", "mask"),
    "invert_mask": OperationBinding("mask_ops", "ensure_mask_uint8", "invert_mask"),
    "apply_mask_to_image": OperationBinding("mask_ops", "apply_mask_to_image", "apply_mask"),
}

_SOURCE_MODULES = frozenset({"preprocess", "frame_operations", "mask_ops", "color", "contours", "edges"})
_EXTERNAL_IMPORTS = frozenset({"__future__", "typing", "dataclasses", "numpy", "cv2", "math"})
NATIVE_EXTENSION_SUFFIX = ".cpython-312-x86_64-linux-gnu.so"


def _native_closure(payload: dict[str, bytes]) -> tuple[dict[str, bytes], dict[str, dict]]:
    """Use the installed, integrity-checked whole numerical package without source reads."""
    expected = {name + NATIVE_EXTENSION_SUFFIX for name in ("algorithms", "_runtime", "_trace")} | {"provenance.json"}
    if set(payload) != expected or any(not isinstance(data, bytes) for data in payload.values()):
        raise CVCodeError("invalid_native_dependency", "The installed CV native dependency inventory is incomplete.")
    if any(not data.startswith(b"\x7fELF") for name, data in payload.items() if name.endswith(".so")):
        raise CVCodeError("invalid_native_dependency", "The installed CV native dependency is not an ELF module.")
    if sum(map(len, payload.values())) > MAX_NATIVE_DEPENDENCY_BYTES:
        raise CVCodeError("native_dependency_limit", "CV native dependencies exceed their byte limit.")
    provenance = json.loads(payload["provenance.json"])
    paths = {f"vision/cv_algorithms/{module}.py" for module in _SOURCE_MODULES} | {
        "screen_selector/cv/code_export/portable_runtime.py", "screen_selector/cv/code_export/portable_trace.py"}
    sources = provenance.get("sources", {}) if isinstance(provenance, dict) else {}
    if (not isinstance(provenance, dict) or provenance.get("schema") != "screph.native-export-provenance.v1"
            or not isinstance(sources, dict) or set(sources) != paths
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in sources.values())):
        raise CVCodeError("invalid_native_dependency", "The installed CV native provenance is invalid.")
    algorithm = "algorithms" + NATIVE_EXTENSION_SUFFIX
    source_map = {module: {"source": f"vision/cv_algorithms/{module}.py",
                          "source_sha256": sources[f"vision/cv_algorithms/{module}.py"],
                          "sha256": digest(payload[algorithm]), "file": algorithm,
                          "role": "native_dependency", "symbols": {}}
                  for module in sorted(_SOURCE_MODULES)}
    return dict(payload), source_map


def build_source_closure(step_types: set[str], *, native_payload: dict[str, bytes] | None = None) -> tuple[dict[str, bytes], dict[str, dict]]:
    for step_type in step_types:
        if step_type not in OPERATIONS:
            raise CVCodeError("unsupported_operation", f"No portable source binding for {step_type}.")
    from runtime.native_payload import payload_files
    payload = payload_files("cv-export") if native_payload is None else native_payload
    if payload is not None:
        return _native_closure(payload)
    from utils.app_paths import get_resource_file
    root = get_resource_file("vision", "cv_algorithms")
    requested: dict[str, set[str]] = {"mask_ops": {"apply_mask_to_image", "mask_coverage"}}
    for step_type in sorted(step_types):
        binding = OPERATIONS.get(step_type)
        if binding is None:
            raise CVCodeError("unsupported_operation", f"No portable source binding for {step_type}.")
        requested.setdefault(binding.module, set()).add(binding.function)
        if binding.builds_output_image:
            requested.setdefault("frame_operations", set()).add("output_image")
    modules: dict[str, tuple[str, ast.Module, dict[str, ast.AST]]] = {}
    selected: dict[str, set[int]] = {}
    pending = [(module, name) for module, names in requested.items() for name in names]
    seen: set[tuple[str, str]] = set()
    while pending:
        module, name = pending.pop()
        if (module, name) in seen:
            continue
        seen.add((module, name))
        if module not in _SOURCE_MODULES:
            raise CVCodeError("unsupported_source", f"Undeclared first-party module: {module}.")
        if module not in modules:
            path = root / f"{module}.py"
            if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
                raise CVCodeError("unavailable_source_asset", f"The installed CV source asset is missing or too large: {module}.")
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            symbols: dict[str, ast.AST] = {}
            for stmt in tree.body:
                if isinstance(stmt, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
                    symbols[stmt.name] = stmt
                elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    for node in ast.walk(stmt):
                        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                            symbols[node.id] = stmt
                elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    for alias in stmt.names:
                        symbols[alias.asname or alias.name.split(".")[0]] = stmt
            modules[module] = source, tree, symbols
        source, tree, symbols = modules[module]
        stmt = symbols.get(name)
        if stmt is None:
            raise CVCodeError("unresolved_source", f"Registered symbol {module}.{name} is missing.")
        selected.setdefault(module, set()).add(stmt.lineno)
        if isinstance(stmt, ast.ImportFrom) and stmt.level:
            if stmt.level != 1 or stmt.module not in _SOURCE_MODULES:
                raise CVCodeError("unsupported_import", f"Unsupported source import in {module}.")
            # Keep the exact statement; materialize every imported symbol it names.
            pending.extend((stmt.module, alias.name) for alias in stmt.names)
        elif isinstance(stmt, (ast.ImportFrom, ast.Import)):
            names = [stmt.module] if isinstance(stmt, ast.ImportFrom) else [a.name for a in stmt.names]
            if any(n.split(".")[0] not in _EXTERNAL_IMPORTS for n in names if n):
                raise CVCodeError("unsupported_import", f"Undeclared external import in {module}.")
        else:
            for node in ast.walk(stmt):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    raise CVCodeError("unsupported_import", f"Nested source import in {module}.{name}.")
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in symbols:
                    pending.append((module, node.id))
    files = {"algorithms/__init__.py": b'"""Declared first-party numerical source closure."""\n'}
    source_map = {}
    for module in sorted(selected):
        source, tree, symbols = modules[module]
        lines = source.splitlines(keepends=True)
        parts = ['"""Exact first-party source statements selected by the CV registry."""\n',
                 'from __future__ import annotations\n\n']
        entries = {}
        for stmt in tree.body:
            if stmt.lineno not in selected[module]:
                continue
            if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
                continue
            start = min([stmt.lineno, *(d.lineno for d in getattr(stmt, "decorator_list", ()))])
            line_no = sum(p.count("\n") for p in parts) + 1
            parts.append("".join(lines[start - 1:stmt.end_lineno]).rstrip() + "\n\n")
            if hasattr(stmt, "name"):
                emitted_lines = "".join(lines[start - 1:stmt.end_lineno]).rstrip().splitlines()
                source_lines = source.splitlines()
                entries[stmt.name] = {
                    "role": "implementation",
                    "range": {
                        "start": {"line": line_no, "column": 1},
                        "end": {"line": line_no + len(emitted_lines) - 1,
                                "column": len(emitted_lines[-1].encode("utf-16-le")) // 2 + 1},
                    },
                    "source_range": {
                        "start": {"line": start, "column": 1},
                        "end": {"line": stmt.end_lineno,
                                "column": len(source_lines[stmt.end_lineno - 1].encode("utf-16-le")) // 2 + 1},
                    },
                }
        data = "".join(parts).encode("utf-8")
        files[f"algorithms/{module}.py"] = data
        source_map[module] = {"source": f"vision/cv_algorithms/{module}.py", "source_sha256": digest(source.encode("utf-8")),
                              "sha256": digest(data), "symbols": entries}
    if sum(map(len, files.values())) > MAX_SOURCE_BYTES:
        raise CVCodeError("source_limit", "CV source closure exceeds its byte limit.")
    return files, source_map
