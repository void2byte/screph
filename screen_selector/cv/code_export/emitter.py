"""Deterministic readable Python emission from the existing compiled plan."""
from __future__ import annotations

import ast
from types import MappingProxyType
from typing import Any

from .compiler import compile_subject
from .contracts import CODE_SCHEMA_VERSION, GENERATOR_VERSION, MAX_SOURCE_BYTES, CVCodeBundle, CVCodeError, CVCodeSubject, CVPortablePlan, canonical_bytes, digest
from .source_registry import OPERATIONS, NATIVE_EXTENSION_SUFFIX, build_source_closure


def _literal(value: Any) -> str:
    # repr of JSON-only data is Python syntax, never caller-provided expressions.
    return repr(value)


def _source_range(lines: list[str], start_line: int, start_column: int = 1) -> dict[str, dict[str, int]]:
    """Return a 1-based Monaco UTF-16, end-exclusive source range."""
    end_line = len(lines)
    return {
        "start": {"line": start_line, "column": start_column},
        "end": {"line": end_line, "column": len(lines[-1].encode("utf-16-le")) // 2 + 1},
    }


def _output_binding(binding: dict) -> dict[str, str]:
    return {
        "producer_node_id": binding["producer_id"],
        "producer_port": binding["producer_port"],
        "output_key": binding["key"],
    }


def _emit_call(op: dict, image: str, mask: str, target: str) -> list[str]:
    binding = OPERATIONS[op["step_type"]]
    function = f"{binding.module}.{binding.function}"
    params = _literal(op["params"])
    if binding.adapter == "image":
        lines = [f"_image, _metrics = {function}({image}, **{params})", f"{target} = {{'image': _image, 'metrics': _metrics}}"]
    elif binding.adapter == "extract_contours":
        lines = [f"{target} = {function}({image}, {params}, {mask})"]
    elif binding.adapter == "detect_contours":
        lines = [f"{target} = {function}({image}, {params}, ui={op['execution_mode'] == 'ui'!r})"]
    elif binding.adapter == "mask":
        lines = [f"{target} = {{'mask': {function}({mask}, {params}) if {mask} is not None else None}}"]
    elif binding.adapter == "invert_mask":
        lines = [f"_mask = {function}({mask})", f"{target} = {{'mask': (255 - _mask).astype('uint8', copy=False) if _mask is not None else None}}"]
    elif binding.adapter == "apply_mask":
        lines = [f"{target} = {{'image': {function}({image}, {mask}), 'preserve_derived_payloads': True}}"]
    else:
        lines = [f"{target} = {function}({image}, {params})"]
    if binding.builds_output_image:
        mode_value = op["params"].get("output_mode", ["binary"])
        modes = mode_value if isinstance(mode_value, list) else [mode_value]
        mode = next((m for m in ("binary", "grayscale", "cutout") if m in modes), "binary")
        lines.append(f"{target}['image'] = frame_operations.output_image({image}, {target}.get('mask'), {mode!r})")
    return lines


def emit_pipeline(plan: CVPortablePlan) -> tuple[bytes, list[dict]]:
    payload = plan.payload
    methods = [op for op in [*payload["presentation_operations"], *payload["operations"]] if op["role"] == "method"]
    modules = sorted({OPERATIONS[op["step_type"]].module for op in methods} | {"mask_ops"})
    if any(OPERATIONS[op["step_type"]].builds_output_image for op in methods):
        modules = sorted(set(modules) | {"frame_operations"})
    lines = [repr(f"Configured CV subject {plan.subject.subject_id}; generated from compiled CV operations."),
             "from .algorithms import " + ", ".join(modules),
             "from ._runtime import validate_input, crop_input, next_frame, output_bundle", "from ._trace import Trace", "",
             f"SOURCE = {_literal(payload['source'])}", f"OUTPUTS = {_literal(payload['outputs'])}", "",
             "def run(image, *, trace=False):", '    """Process the declared source image; coordinates remain ROI-local with an explicit offset."""',
             "    image = validate_input(image, SOURCE)", "    _trace = Trace(trace)"]
    mapping = []

    def add(statement: str):
        lines.append("    " + statement)

    def trace_call(op, source="SOURCE", inputs=()):
        add(f"_trace.capture({op['id']!r}, {op['step_type']!r}, {_literal(op.get('params',{}))}, _result, {source}, {_literal(inputs)})")

    if payload["presentation_operations"]:
        add("_frame = {'image': image, 'mask': None, 'contours': None}")
        for op in payload["presentation_operations"]:
            start = len(lines) + 1
            add(f"# Presentation operation {op['id']!r}: {op['step_type']}")
            add("_image = mask_ops.apply_mask_to_image(_frame['image'], _frame.get('mask')) if mask_ops.mask_coverage(_frame.get('mask')) > 0 else _frame['image']")
            for statement in _emit_call(op, "_image", "_frame.get('mask')", "_result"):
                add(statement)
            trace_call(op,"{**SOURCE, 'roi': [0, 0, SOURCE['shape'][1], SOURCE['shape'][0]]}")
            add("_frame = next_frame({**_frame, 'image': _image}, _result)")
            mapping.append({"node_id": op["id"], "method_id": op["step_type"], "file": "pipeline.py",
                            "role": "implementation", "range": _source_range(lines, start)})
        add("image = _frame['image']")
    add("image = crop_input(image, SOURCE['roi'])")
    add("_base = {'image': image, 'mask': None, 'contours': None}")
    add("_values = {}")
    if payload["kind"] in {"linear", "single"}:
        add("_frame = dict(_base)")
        for op in payload["operations"]:
            implementation_start = len(lines) + 1
            add(f"# {op['id']!r}: {op['step_type']}")
            add("_image = mask_ops.apply_mask_to_image(_frame['image'], _frame.get('mask')) if mask_ops.mask_coverage(_frame.get('mask')) > 0 else _frame['image']")
            for statement in _emit_call(op, "_image", "_frame.get('mask')", "_result"):
                add(statement)
            trace_call(op)
            for binding in payload["outputs"]:
                if binding["producer_id"] == op["id"]:
                    output_start = len(lines) + 1
                    add(f"_values[{binding['key']!r}] = _result.get({binding['producer_port']!r})")
                    mapping.append({"node_id": op["id"], "file": "pipeline.py", "role": "output_use",
                                    "output_binding": _output_binding(binding), "range": _source_range(lines, output_start)})
            add("_frame = next_frame({**_frame, 'image': _image}, _result)")
            mapping.append({"node_id": op["id"], "method_id": op["step_type"], "file": "pipeline.py",
                            "role": "implementation", "range": _source_range(lines, implementation_start)})
    else:
        variables = {op["id"]: f"_node_{i}" for i, op in enumerate(payload["operations"])}
        for op in payload["operations"]:
            variable = variables[op["id"]]
            incoming = [e for e in payload["edges"] if e["target_node_id"] == op["id"]]
            if op["step_type"] == "source_image":
                add(f"{variable} = {{'image': image}}")
                add(f"{variable}_frame = dict(_base)")
                continue
            if op["step_type"] in {"result_output", "preview_output"}:
                continue
            add(f"# {op['id']!r}: {op['step_type']}")
            add("_inputs = {" + ", ".join(f"{e['target_port_key']!r}: {variables[e['source_node_id']]}.get({e['source_port_key']!r})" for e in incoming) + "}")
            ordered = sorted(incoming, key=lambda e: (0 if e['target_port_key'] == 'image' else 1 if e['target_port_key'] == 'mask' else 2, e['target_port_key'], e['input_order']))
            source_frame = variables[ordered[0]['source_node_id']] + "_frame" if ordered else "_base"
            if op["step_type"].startswith("reroute_"):
                kind = op["step_type"].removeprefix("reroute_")
                add(f"{variable} = {{{kind + '_out'!r}: _inputs.get({kind + '_in'!r})}}")
                add(f"{variable}_frame = {source_frame}")
                continue
            add(f"_upstream = {source_frame}")
            add("_image = _inputs.get('image')")
            add("if _image is None:")
            add("    _image = mask_ops.apply_mask_to_image(_upstream['image'], _upstream.get('mask')) if mask_ops.mask_coverage(_upstream.get('mask')) > 0 else _upstream['image']")
            start = len(lines) + 1
            for statement in _emit_call(op, "_image", "_inputs.get('mask')", "_result"):
                add(statement)
            trace_call(op, inputs=[{'node': e['source_node_id'], 'port': e['source_port_key'],
                                   'input': e['target_port_key'], 'input_order': e['input_order']} for e in incoming])
            add(f"{variable}_frame = next_frame({{**_inputs, 'image': _image}}, _result)")
            add(f"{variable} = {variable}_frame")
            mapping.append({"node_id": op["id"], "method_id": op["step_type"], "file": "pipeline.py",
                            "role": "implementation", "range": _source_range(lines, start)})
        for binding in payload["outputs"]:
            start = len(lines) + 1
            add(f"_values[{binding['key']!r}] = {variables[binding['producer_id']]}.get({binding['producer_port']!r})")
            mapping.append({"node_id": binding["producer_id"], "file": "pipeline.py", "role": "output_use",
                            "output_binding": _output_binding(binding), "range": _source_range(lines, start)})
    add("return _trace.finish(output_bundle(_values, OUTPUTS, SOURCE))")
    text = "\n".join(lines) + "\n"
    ast.parse(text)
    return text.encode("utf-8"), mapping


_VERIFY_SCRIPT = '''"""Explicit candidate launch entrypoint; imports never start CV execution."""
from pathlib import Path
import importlib.util
import sys

def main():
    package_root = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("delivered_cv", package_root / "__init__.py", submodule_search_locations=[str(package_root)])
    package = importlib.util.module_from_spec(spec)
    sys.modules["delivered_cv"] = package
    spec.loader.exec_module(package)
    import numpy as np
    from delivered_cv.pipeline import run
    from delivered_cv._runtime import write_result, runtime_identity
    image = np.load(sys.argv[1], allow_pickle=False)
    write_result({'output': run(image), 'environment': runtime_identity()}, sys.argv[2])

if __name__ == "__main__":
    main()
'''


def generate_bundle(subject: CVCodeSubject | CVPortablePlan, *, native_payload: dict[str, bytes] | None = None) -> CVCodeBundle:
    from utils.app_paths import get_resource_file
    captured = subject.subject if isinstance(subject, CVPortablePlan) else subject
    try:
        plan = subject if isinstance(subject, CVPortablePlan) else compile_subject(subject)
        payload = plan.payload
        step_types = {op["step_type"] for op in [*payload["presentation_operations"], *payload["operations"]] if op["role"] == "method"}
        files, source_map = build_source_closure(step_types, native_payload=native_payload)
        native = "algorithms" + NATIVE_EXTENSION_SUFFIX in files
        source, node_map = emit_pipeline(plan)
        files.update({"__init__.py": b'"""Configured CV method source package."""\n', "pipeline.py": source,
                      "verify_candidate.py": _VERIFY_SCRIPT.encode("utf-8")})
        if native:
            from runtime.native_payload import ABI_GUARD_SOURCE
            files["__init__.py"] += ABI_GUARD_SOURCE
        else:
            files.update({"_runtime.py": get_resource_file("screen_selector", "cv", "code_export", "portable_runtime.py").read_bytes(),
                          "_trace.py": get_resource_file("screen_selector", "cv", "code_export", "portable_trace.py").read_bytes()})
        if sum(len(data) for name, data in files.items() if name.endswith(".py")) > MAX_SOURCE_BYTES:
            raise CVCodeError("source_limit", "CV generated source exceeds its byte limit.")
        for name, data in files.items():
            if name.endswith(".py"):
                ast.parse(data.decode("utf-8"), filename=name)
        requirements = ("numpy>=1.24", "opencv-python>=4.8")
        files["requirements.txt"] = ("\n".join(requirements) + "\n").encode()
        file_records = [{"path": name, "sha256": digest(data), "size": len(data),
                         "media_type": "application/octet-stream" if name.endswith(".so") else
                                       "text/x-python" if name.endswith(".py") else
                                       "application/json" if name.endswith(".json") else "text/plain",
                         "role": "cv_method_code" if name.endswith(".py") else "cv_dependencies"}
                        for name, data in sorted(files.items())]
        pipeline_digest = digest(source)
        for anchor in node_map:
            anchor["file_sha256"] = pipeline_digest
        manifest = {"json_role": "cv_code_manifest", "schema_version": CODE_SCHEMA_VERSION, "generator": GENERATOR_VERSION,
                    "subject_id": captured.subject_id, "package_name": captured.package_name, "plan_digest": plan.plan_digest,
                    "compiled_plan_digest": payload["compiled_plan_digest"], "entrypoint": {"module": "pipeline", "callable": "run"},
                    "input": payload["source"], "outputs": payload["outputs"], "requirements": list(requirements),
                    "files": file_records, "source_closure": source_map, "source_map": node_map,
                    "inspection": {"schema": "cv.processing-trace.v1", "on_demand": True},
                    "verification": {"status": "not_verified"}, "draft": captured.draft}
        if native:
            manifest["native_runtime"] = {"implementation": "cpython", "python": "3.12", "platform": "linux", "machine": "x86_64"}
        if payload["kind"] == "graph":
            manifest["edges"] = payload["edges"]
            manifest["omitted_node_ids"] = payload["omitted_node_ids"]
        manifest["bundle_digest"] = digest(canonical_bytes(manifest))
        files["manifest.json"] = canonical_bytes(manifest) + b"\n"
        return CVCodeBundle(captured.subject_id, MappingProxyType(files), manifest, requirements)
    except CVCodeError as exc:
        issue = exc.issue
        if not issue.subject_id:
            from dataclasses import replace
            issue = replace(issue, subject_id=captured.subject_id)
        return CVCodeBundle(captured.subject_id, issues=(issue,))
    except (ValueError, TypeError, OSError, KeyError) as exc:
        from .contracts import CVCodeIssue
        return CVCodeBundle(captured.subject_id, issues=(CVCodeIssue("invalid_cv_source", str(exc), captured.subject_id),))
