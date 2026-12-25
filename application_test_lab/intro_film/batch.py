"""Model-free program reuses the exact owner-saved CV recipe on ordered files.

This program is authored as a route fixture, not attributed to an embedded Agent.
The public runtime returns and owns typed observations and spatial provenance.
"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import monotonic


def run_batch(project, project_sha256, subject_id, paths, binding_sha256):
    from automation_runtime import evaluate_project_cv
    from screen_selector.selector.persistence.project_location import read_project_document
    if read_project_document(Path(project))[1] != project_sha256:
        raise ValueError("Saved project changed before batch execution")
    observations = []
    for item in paths:
        path = Path(item["path"]).resolve(strict=True)
        if sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Input image changed before batch execution")
        observation = evaluate_project_cv(project, subject_id, path).to_dict()
        if (observation["project_sha256"] != project_sha256
                or observation["binding_sha256"] != binding_sha256
                or observation["subject_id"] != subject_id or observation["method"] != "Contours"
                or observation["status"] != "ok"):
            raise ValueError("Runtime did not execute the exact saved recipe")
        observations.append({"path": str(path), "source_file_sha256": item["sha256"],
                             "observation": observation})
    if read_project_document(Path(project))[1] != project_sha256:
        raise ValueError("Batch modified the saved project")
    return {"format": "screph.intro-film.batch.v1", "program_origin": "model-free route fixture",
            "api": "automation_runtime.evaluate_project_cv", "observations": observations}


def execute_batch(frozen, inputs, output, python, *, should_stop=lambda: False):
    from application_test_lab.journeys.explorer_items_program import _launch
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    spec = {"project": frozen["project_path"], "project_sha256": frozen["project_sha256"],
            "subject_id": frozen["subject_id"], "binding_sha256": frozen["binding_sha256"],
            "paths": [{"path": str(item.path), "sha256": item.sha256} for item in inputs]}
    spec_path, result_path = output / "input.json", output / "result.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    source = Path(__file__).resolve()
    program_path = output / "program.py"
    program_path.write_bytes(source.read_bytes())
    command = [str(python), "-I", str(program_path), "--runtime-root", str(source.parents[2]),
               "--input", str(spec_path), "--output", str(result_path)]
    process, streams = _launch(command, output)
    deadline = monotonic() + 80
    try:
        while process.poll() is None:
            if should_stop() or monotonic() > deadline:
                raise RuntimeError("Native batch program cancelled or exceeded its deadline")
            try:
                process.wait(timeout=.1)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        streams.close()
    if process.returncode:
        raise RuntimeError("Native batch failed: " + (output / "stderr.txt").read_text(encoding="utf-8")[-4000:])
    result = json.loads(result_path.read_text(encoding="utf-8"))
    counts = [int(row["observation"]["metrics"].get("contours_count", -1)) for row in result["observations"]]
    if counts != [item.expected_count for item in inputs]:
        raise AssertionError("Saved recipe batch did not return the teaching counts 6/6/5: " + str(counts))
    result.update(counts=counts, result_path=str(result_path), program_path=str(program_path),
                  program_sha256=sha256(program_path.read_bytes()).hexdigest(), exit_code=process.returncode,
                  owned_process_stopped=process.poll() is not None, python_executable=str(python))
    return result


def main():
    import argparse
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-root", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.runtime_root).resolve(strict=True)))
    spec = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = run_batch(**spec)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
