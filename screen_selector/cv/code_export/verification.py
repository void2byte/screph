"""CV differential verification over the existing controlled Final Code service."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import uuid
from typing import Any, Mapping

import numpy as np

from .compiler import compile_subject
from .contracts import MAX_SOURCE_BYTES, MAX_NATIVE_DEPENDENCY_BYTES, CVCodeBundle, CVCodeError, CVCodeSubject, CVPortablePlan, canonical_bytes, digest
from .portable_runtime import crop_input, output_bundle, runtime_identity, numerical_runtime_identity, validate_input

MAX_VERIFICATION_INPUTS = 8
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_BYTES = 128 * 1024 * 1024


def compare_outputs(reference: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
    """Strict typed equality: no global tolerance, absent/empty/error remain distinct."""
    differences = []

    def compare(left: Any, right: Any, path: str):
        if len(differences) >= 100:
            return
        if isinstance(left, np.ndarray) or isinstance(right, np.ndarray):
            if not isinstance(left, np.ndarray) or not isinstance(right, np.ndarray):
                differences.append({"path": path, "reason": "payload_type"})
            elif left.shape != right.shape or left.dtype != right.dtype:
                differences.append({"path": path, "reason": "array_contract", "expected_shape": list(left.shape),
                                    "actual_shape": list(right.shape), "expected_dtype": str(left.dtype), "actual_dtype": str(right.dtype)})
            elif not np.array_equal(left, right):
                differences.append({"path": path, "reason": "array_values", "different_values": int(np.count_nonzero(left != right))})
            return
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            if set(left) != set(right):
                differences.append({"path": path, "reason": "keys", "missing": sorted(set(left) - set(right)), "unexpected": sorted(set(right) - set(left))})
            for key in sorted(set(left) & set(right)):
                compare(left[key], right[key], path + "." + str(key))
            return
        if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
            if len(left) != len(right):
                differences.append({"path": path, "reason": "length", "expected": len(left), "actual": len(right)})
            for i, (a, b) in enumerate(zip(left, right)):
                compare(a, b, f"{path}[{i}]")
            return
        if type(left) is not type(right) or left != right:
            differences.append({"path": path, "reason": "value", "expected": left, "actual": right})

    compare(reference, candidate, "output")
    return {"passed": not differences, "comparator": "screph.cv.typed-exact.1", "differences": differences}


def reference_output(plan: CVPortablePlan, image: np.ndarray, *, checkpoint=None, python_executable: str | Path | None = None) -> dict:
    """Run the existing compiled desktop runtime; never rerun emitted candidate here."""
    from screen_selector.cv.methods.core.types import CVFrame, CVExecutionContext, CVExecutionMode
    from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

    payload = plan.payload
    image = validate_input(image, payload["source"])
    prefix = payload["presentation_operations"]
    if prefix:
        spec = PipelineSpec(cv_mode=payload["cv_mode"], steps=[StepSpec(op["id"], op["step_type"], params=op["params"]) for op in prefix])
        frame, _ = run_pipeline_on_frame_traced(CVFrame(image=image, base_image=image), spec, panel=None, checkpoint=checkpoint,
            python_executable=str(python_executable) if python_executable is not None else None)
        if frame.normalized_status().value in {"runtime_error", "user_config_error", "developer_bug"}:
            raise CVCodeError("reference_failed", "Presentation reference execution failed.")
        image = frame.working_image
    image = crop_input(image, payload["source"]["roi"])
    frame = CVFrame(image=image, base_image=image)
    if payload["kind"] == "single":
        operation = plan.runtime_plan.operations[0]
        result = operation.implementation.run_node_result(frame, dict(payload["operations"][0]["params"]),
            context=CVExecutionContext(mode=CVExecutionMode.UI, panel=None,
                python_executable=str(python_executable) if python_executable is not None else None))
        status = result.normalized_status().value
        values = {binding["key"]: getattr(result, binding["producer_port"], None) for binding in payload["outputs"]}
    elif payload["kind"] == "graph":
        from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
        result, _ = run_method_flow_on_frame_traced(frame, plan.runtime_spec, panel=None, compiled_plan=plan.runtime_plan, checkpoint=checkpoint,
            python_executable=str(python_executable) if python_executable is not None else None)
        status = result.normalized_status().value
        values = result.artifacts["compiled_result_values"]
    else:
        result, _ = run_pipeline_on_frame_traced(frame, plan.runtime_spec, panel=None, compiled_plan=plan.runtime_plan, checkpoint=checkpoint,
            python_executable=str(python_executable) if python_executable is not None else None)
        status = result.normalized_status().value
        values = result.artifacts["compiled_result_values"]
    if status in {"runtime_error", "user_config_error", "developer_bug"}:
        raise CVCodeError("reference_failed", "The exact compiled reference did not produce valid CV outputs.")
    return output_bundle(values, payload["outputs"], payload["source"])


def _read_result(root: Path) -> dict:
    metadata = root / "outputs.json"
    if not metadata.is_file() or metadata.is_symlink() or metadata.stat().st_size > 8 * 1024 * 1024:
        raise CVCodeError("invalid_candidate_output", "Candidate output metadata is missing or exceeds its limit.")
    def reject_nonfinite(value):
        raise CVCodeError("invalid_candidate_output", f"Candidate metadata contains a non-finite value: {value}.")
    data = json.loads(metadata.read_bytes(), parse_constant=reject_nonfinite)
    used_bytes = 0

    def decode(value, depth=0):
        nonlocal used_bytes
        if depth > 32:
            raise CVCodeError("candidate_output_depth", "Candidate output nesting exceeds its limit.")
        if isinstance(value, dict) and "array_ref" in value:
            if set(value) != {"array_ref", "sha256", "size"}:
                raise CVCodeError("invalid_candidate_array", "Candidate array reference fields are invalid.")
            name = value["array_ref"]
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".npy"):
                raise CVCodeError("invalid_candidate_array", "Candidate array reference escapes the output directory.")
            path = root / name
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                raise CVCodeError("invalid_candidate_array", "Candidate output array is not a contained regular file.")
            size = path.stat().st_size
            used_bytes += size
            if size != value["size"] or used_bytes > MAX_OUTPUT_BYTES:
                raise CVCodeError("candidate_output_limit", "Candidate output size exceeds the declared limit.")
            raw = path.read_bytes()
            if digest(raw) != value["sha256"]:
                raise CVCodeError("candidate_output_integrity", "Candidate array hash mismatch.")
            import io
            return np.load(io.BytesIO(raw), allow_pickle=False)
        if isinstance(value, dict):
            return {key: decode(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list):
            return [decode(item, depth + 1) for item in value]
        return value

    value = decode(data)
    if not isinstance(value, dict) or set(value) != {"output", "environment"}:
        raise CVCodeError("invalid_candidate_output", "Candidate result envelope is incomplete.")
    return value


class CVVerificationService:
    """One bounded worker operation with cancellation delegated to Final Code."""
    def __init__(self, subject: CVCodeSubject, bundle: CVCodeBundle, inputs: Mapping[str, np.ndarray], *,
                 python_executable: str | Path, work_directory: str | Path,
                 candidate_directory: str | Path | None = None, timeout_seconds: float = 30.0):
        if not bundle.ready:
            raise CVCodeError("unsupported_bundle", "Only a complete source bundle can be checked.")
        if not 1 <= len(inputs) <= MAX_VERIFICATION_INPUTS or any(not isinstance(k, str) or not k for k in inputs):
            raise CVCodeError("verification_inputs", "Verification requires one to eight named frozen inputs.")
        if any(not isinstance(v, np.ndarray) or v.nbytes > MAX_INPUT_BYTES for v in inputs.values()):
            raise CVCodeError("verification_input_limit", "Verification input exceeds its byte/type limit.")
        if not 0 < timeout_seconds <= 300:
            raise CVCodeError("verification_timeout", "Candidate timeout must be in 0..300 seconds.")
        executable = Path(python_executable).expanduser().absolute()
        executable.stat()
        if not executable.is_file():
            raise CVCodeError("verification_python", "The exact Python executable is unavailable.")
        self.subject, self.bundle = subject, bundle
        self.inputs = {key: value.copy() for key, value in inputs.items()}
        self.executable = executable
        self.work_directory = Path(work_directory).resolve(strict=True)
        self.candidate_directory = None
        if candidate_directory is not None:
            candidate = Path(candidate_directory).absolute()
            if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()) for p in [candidate, *candidate.parents]):
                raise CVCodeError("candidate_path", "Candidate directory traverses a link or junction.")
            self.candidate_directory = candidate.resolve(strict=True)
        self.timeout_seconds = float(timeout_seconds)
        self._cancel = threading.Event()
        self._execution = None
        self._started = False

    def _snapshot_candidate(self):
        from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes
        from ide_interaction.codegen.editor_documents.write_guards import EditorFileOperationError
        from .materialization import _regular_target, _bounded_read
        files = dict(self.bundle.files)
        if self.candidate_directory is None:
            return files
        paths = {name: _regular_target(self.candidate_directory, name) for name in files}
        try:
            with guard_codegen_workspace_writes(paths.values()):
                for name, path in paths.items():
                    data = _bounded_read(_regular_target(self.candidate_directory, name),
                                         MAX_SOURCE_BYTES if name.endswith(".py") else MAX_NATIVE_DEPENDENCY_BYTES)
                    if data is None:
                        raise CVCodeError("candidate_path", f"Declared candidate file is missing: {name}.")
                    if name.endswith(".so") and digest(data) != digest(files[name]):
                        raise CVCodeError("candidate_dependency_changed", f"Candidate native dependency differs from its delivered identity: {name}.")
                    files[name] = data
                if sum(map(len, files.values())) > 64 * 1024 * 1024:
                    raise CVCodeError("code_files_limit", "Candidate package exceeds its 64 MiB limit.")
        except EditorFileOperationError as exc:
            raise CVCodeError("candidate_editor_conflict", str(exc)) from exc
        return files

    def cancel(self):
        self._cancel.set()
        if self._execution is not None:
            self._execution.stop("CV verification cancelled")

    def _checkpoint(self):
        if self._cancel.is_set():
            raise CVCodeError("verification_cancelled", "CV verification was cancelled.")

    def run(self) -> dict:
        from ide_interaction.codegen.final_code_execution import FinalCodeExecutionService
        from runtime.process_host import ProcessLaunchSpec, ProcessSubjectRef

        if self._started:
            raise CVCodeError("verification_reused", "A verification service can run only once.")
        self._started = True
        plan = compile_subject(self.subject)
        if plan.plan_digest != self.bundle.manifest["plan_digest"]:
            raise CVCodeError("stale_bundle", "Generated code belongs to another compiled subject.")
        candidate_files = self._snapshot_candidate()
        session = self.work_directory / ("cv_verify_" + uuid.uuid4().hex)
        session.mkdir(exist_ok=False)
        code = session / "candidate"
        code.mkdir()
        hashes = {}
        for name, data in candidate_files.items():
            path = code / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            hashes[name] = digest(data)
        report = {"json_role": "cv_equivalence_report", "schema_version": "1.0.0", "subject_id": self.subject.subject_id,
                  "plan_digest": plan.plan_digest, "delivered_bundle_digest": self.bundle.manifest["bundle_digest"],
                  "candidate_files": hashes, "comparator": "screph.cv.typed-exact.1", "status": "running", "inputs": []}
        report["candidate_origin"] = "working_copy_snapshot" if self.candidate_directory else "generated_snapshot"
        report["source_binding"] = plan.payload["source"]
        report["environment_policy"] = "python-version-and-numeric-native-binaries.1"
        try:
            reference_environment = runtime_identity()
            report["reference_environment"] = reference_environment
            for index, (input_id, image) in enumerate(self.inputs.items()):
                self._checkpoint()
                reference = reference_output(plan, image, checkpoint=self._checkpoint,
                    python_executable=self.executable)
                # Reference stays in the host; no reference file is writable by candidate.
                input_path = session / f"input_{index:03d}.npy"
                np.save(input_path, image, allow_pickle=False)
                input_hash = digest(input_path.read_bytes())
                output_path = session / f"output_{index:03d}"
                entry = code / "verify_candidate.py"
                inherited = ("SystemRoot", "WINDIR", "TEMP", "TMP") if sys.platform == "win32" else ("HOME", "LANG", "LC_ALL", "TMPDIR")
                spec = ProcessLaunchSpec(launch_id="cv-verify-" + uuid.uuid4().hex, executable=str(self.executable),
                    argv=("-I", str(entry), str(input_path), str(output_path)), cwd=str(code),
                    subject=ProcessSubjectRef(self.subject.subject_id, plan.plan_digest, str(entry), "sha256:" + hashes["verify_candidate.py"]),
                    inherited_environment=tuple(name for name in inherited if name in os.environ), timeout_seconds=self.timeout_seconds,
                    stop_grace_seconds=2.0)
                self._execution = FinalCodeExecutionService(spec)
                try:
                    self._execution.start()
                    snapshot = self._execution.wait_terminal(timeout=self.timeout_seconds + 15)
                    self._checkpoint()
                    if snapshot.state != "completed":
                        raise CVCodeError("candidate_execution_failed", f"Candidate ended {snapshot.state}: {snapshot.stderr.tail or snapshot.error}")
                    candidate = _read_result(output_path)
                    comparison = compare_outputs(reference, candidate["output"])
                    if numerical_runtime_identity(reference_environment) != numerical_runtime_identity(candidate["environment"]):
                        comparison["passed"] = False
                        comparison["differences"].append({"path": "environment", "reason": "implementation_identity_mismatch"})
                    if digest(input_path.read_bytes()) != input_hash:
                        raise CVCodeError("candidate_input_changed", "Candidate modified its frozen input file.")
                    for name, expected in hashes.items():
                        if digest((code / name).read_bytes()) != expected:
                            raise CVCodeError("candidate_source_changed", f"Candidate changed source during execution: {name}.")
                    report["inputs"].append({"input_id": input_id, "input_sha256": input_hash,
                                             "ports": sorted(reference["ports"]), "candidate_environment": candidate["environment"],
                                             "process_receipt": snapshot.receipt.to_document() if snapshot.receipt else None, **comparison})
                finally:
                    self._execution.close(timeout_seconds=10)
                    self._execution = None
            report["status"] = "passed" if all(item["passed"] for item in report["inputs"]) else "mismatch"
        except (CVCodeError, OSError, ValueError, TimeoutError, RuntimeError, TypeError, KeyError) as exc:
            report["status"] = "cancelled" if self._cancel.is_set() else "failed"
            report["issue"] = exc.issue.to_dict() if isinstance(exc, CVCodeError) else {"code": "verification_failed", "message": str(exc)}
        report["report_path"] = str(session / "report.json")
        (session / "report.json").write_bytes(canonical_bytes(report) + b"\n")
        return report


def create_verification(subject: CVCodeSubject, bundle: CVCodeBundle, inputs: Mapping[str, np.ndarray], **kwargs) -> CVVerificationService:
    return CVVerificationService(subject, bundle, inputs, **kwargs)
