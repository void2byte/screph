"""Trace exact saved CV calls; never supply geometry or a detector to the code."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


def main():
    parser = argparse.ArgumentParser()
    for name in ("candidate", "candidate-sha256", "project", "image", "output", "trace", "project-sha256", "cv-python"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--gui", action="store_true")
    args = parser.parse_args()
    candidate = Path(args.candidate).resolve(strict=True)
    if sha256(candidate.read_bytes()).hexdigest() != args.candidate_sha256:
        raise ValueError("Frozen candidate changed before execution")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import automation_runtime
    import automation_runtime.project_cv as runtime
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path
    evaluate, observations = runtime.evaluate_project_cv, []

    def traced(project_path, subject_id, frame, *, checkpoint=None, allow_custom_execution=False, python_executable=None):
        if len(observations) >= 20:
            raise ValueError("Generated candidate exceeded its saved-CV call limit")
        path = safe_project_path(project_path)
        if read_project_document(path)[1] != args.project_sha256:
            raise ValueError("Generated candidate used a different saved project revision")
        if (allow_custom_execution is not True or not isinstance(python_executable, str)
                or Path(python_executable).resolve(strict=True) != Path(args.cv_python).resolve(strict=True)):
            raise ValueError("Generated candidate omitted reviewed execution consent or changed the selected CV runtime")
        result = evaluate(path, subject_id, frame, checkpoint=checkpoint,
                          allow_custom_execution=allow_custom_execution, python_executable=python_executable)
        if read_project_document(path)[1] != args.project_sha256:
            raise ValueError("Generated candidate modified the saved project")
        observations.append(json.loads(json.dumps(result.to_dict(), ensure_ascii=False, allow_nan=False)))
        return result

    runtime.evaluate_project_cv = traced
    automation_runtime.evaluate_project_cv = traced
    sys.argv = [str(candidate), "--project", args.project, "--cv-python", args.cv_python,
                "--image", args.image, "--output", args.output] + (["--gui"] if args.gui else [])
    try:
        runpy.run_path(str(candidate), run_name="__main__")
    finally:
        encoded = json.dumps({"format": "screph.lab-project-cv-trace.v1", "observations": observations},
                             ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > 512_000:
            raise ValueError("Generated candidate exceeded its execution trace limit")
        Path(args.trace).write_bytes(encoded)


if __name__ == "__main__":
    main()
