"""Finite subprocess entry point tracing the frozen Code candidate's CV calls.

This instrumentation observes the public API; it never creates a detector or
supplies semantic coordinates to the candidate.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


MAX_TRACE_BYTES = 512_000
MAX_RUNTIME_CALLS = 20


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--trace", required=True)
    parser.add_argument("--project-sha256", required=True)
    arguments = parser.parse_args()
    candidate = Path(arguments.candidate).resolve(strict=True)
    if sha256(candidate.read_bytes()).hexdigest() != arguments.candidate_sha256:
        raise ValueError("Frozen candidate changed before execution")
    # -I excludes user and environment search paths. Admit this checkout's
    # verified runtime explicitly; the candidate itself remains a frozen file.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import automation_runtime
    import automation_runtime.project_cv as runtime
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path

    evaluate = runtime.evaluate_project_cv
    observations: list[dict] = []

    def traced(project_path, subject_id, frame, *, checkpoint=None):
        if len(observations) >= MAX_RUNTIME_CALLS:
            raise ValueError("Frozen candidate exceeded the runtime call limit")
        record = {"status": "failed", "subject_id": str(subject_id)[:100]}
        observations.append(record)
        path = safe_project_path(project_path)
        if read_project_document(path)[1] != arguments.project_sha256:
            raise ValueError("Code called a different project revision")
        result = evaluate(path, subject_id, frame, checkpoint=checkpoint)
        if read_project_document(path)[1] != arguments.project_sha256:
            raise ValueError("Code changed the project during evaluation")
        # Capture before returning to generated code: CV observations contain
        # mutable dictionaries, which the caller may edit for its own output.
        snapshot = json.loads(json.dumps(result.to_dict(), ensure_ascii=False, allow_nan=False))
        record.clear()
        record.update(snapshot)
        return result

    runtime.evaluate_project_cv = traced
    automation_runtime.evaluate_project_cv = traced
    sys.argv = [str(candidate), "--image", arguments.image, "--output", arguments.output]
    try:
        runpy.run_path(str(candidate), run_name="__main__")
    finally:
        encoded = json.dumps({"format": "screph.lab-project-cv-trace.v1", "observations": observations},
                             ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_TRACE_BYTES:
            raise ValueError("Code execution trace exceeded its limit")
        Path(arguments.trace).write_bytes(encoded)


if __name__ == "__main__":
    main()
