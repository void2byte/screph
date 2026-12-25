"""Observe the agent program's actual CV and virtual input calls in Runtime.

This wrapper supplies neither geometry nor a recognition algorithm.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


def main():
    parser = argparse.ArgumentParser()
    for name in ("candidate", "candidate-sha256", "project", "project-sha256", "cv-python", "image", "output", "trace"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    candidate = Path(args.candidate).resolve(strict=True)
    if sha256(candidate.read_bytes()).hexdigest() != args.candidate_sha256:
        raise ValueError("Agent-authored program changed before Runtime execution")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import automation_runtime
    import automation_runtime.project_cv as cv_runtime
    import screph_input.actuation as input_runtime
    from screen_selector.selector.persistence.project_location import read_project_document
    evaluate = cv_runtime.evaluate_project_cv
    observations, records = [], []

    def traced(project_path, subject_id, frame, **kwargs):
        if (len(observations) >= 4 or read_project_document(Path(project_path))[1] != args.project_sha256
                or kwargs.get("allow_custom_execution") is not True
                or Path(kwargs.get("python_executable") or "").resolve() != Path(args.cv_python).resolve()):
            raise ValueError("Runtime CV call changed the saved recipe, interpreter or consent")
        result = evaluate(project_path, subject_id, frame, **kwargs)
        if read_project_document(Path(project_path))[1] != args.project_sha256:
            raise ValueError("Program modified its saved recipe")
        observations.append(result.to_dict())
        return result

    original = input_runtime.RecordingGuiActuator

    class ObservedActuator(original):
        def _record(self, action, payload):
            if len(records) >= 8 or action not in {"move", "click"}:
                raise ValueError("Demo permits only bounded virtual movement and one click")
            super()._record(action, payload)
            records.append({"action": action, "payload": dict(payload)})

    cv_runtime.evaluate_project_cv = automation_runtime.evaluate_project_cv = traced
    input_runtime.RecordingGuiActuator = automation_runtime.RecordingGuiActuator = ObservedActuator
    sys.argv = [str(candidate), "--project", args.project, "--cv-python", args.cv_python,
                "--image", args.image, "--output", args.output]
    try:
        runpy.run_path(str(candidate), run_name="__main__")
    finally:
        encoded = json.dumps({"format": "screph.explorer-demo-trace.v1", "observations": observations,
                              "actuation": records}, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > 512_000:
            raise ValueError("Execution trace exceeds its bounded size")
        Path(args.trace).write_bytes(encoded)


if __name__ == "__main__":
    main()
