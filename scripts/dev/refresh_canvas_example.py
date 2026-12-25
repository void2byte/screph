"""Rebuild the bundled Canvas example after its CV method sources changed.

The example in application_test_lab/fixtures/canvas_project stores generated CV
packages and the digests of the method sources they came from. When contours,
mask_ops, edges, frame_operations or a portable_*.py module changes, the program
refuses to open the example until it is rebuilt.

Run from the repository root with an empty work folder:

    python -X utf8 scripts/dev/refresh_canvas_example.py <work folder> [--apply]

Without --apply the result stays in the work folder. The archived Python files are
also listed in scripts/nuitka_build_manifest.json; test_build_resources.py reports
a difference.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "application_test_lab/fixtures/canvas_project"
RECORDING = ROOT / "application_test_lab/fixtures/recorded_agent/project-code.json"


def write_json(path: Path, value) -> bytes:
    data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    path.write_bytes(data)
    return data


def refresh(work: Path, apply: bool) -> Path:
    """Regenerate the CV packages and agent documents; return the manifest of the result."""
    from application_test_lab.guided_tour.io_utils import digest
    from application_test_lab.guided_tour.saved_project import freeze_project
    from screen_selector.selector.project_io.file_ops import _refresh_cv_relocation

    old_bytes = (FIXTURE / "manifest.json").read_bytes()
    old = json.loads(old_bytes)
    tree = work / "tree"
    shutil.copytree(FIXTURE / "project", tree, ignore=shutil.ignore_patterns(".screph-locks", "*.lock"))
    artifacts = tree / "SCREPH_SOURCE_PROJECT/canvas_tutorial_artifacts"
    # The example carries only the current generation.
    for generated in ("agent_documents", "cv_code"):
        shutil.rmtree(artifacts / generated)
    _refresh_cv_relocation(artifacts.parent / "canvas_tutorial.json", result_root=tree)
    for lock in list(tree.rglob("*.lock")):
        lock.unlink()
    for folder in list(tree.rglob(".screph-locks")):
        shutil.rmtree(folder)
    provenance = dict(old["provenance"])
    provenance["cv_export_refresh"] = {
        "date": date.today().isoformat(),
        "reason": "Refresh the generated CV packages from the current method sources; "
                  "the Canvas inputs and CV records are unchanged.",
        "previous_manifest_sha256": digest(old_bytes),
    }
    manifest = freeze_project(tree / "canvas_tutorial.json", tree / "test-images", old["cv_records"],
                              work / "frozen", provenance=provenance)
    if not apply:
        return manifest
    shutil.rmtree(FIXTURE / "project")
    shutil.copytree(manifest.parent / "project", FIXTURE / "project")
    shutil.copyfile(manifest, FIXTURE / "manifest.json")
    return FIXTURE / "manifest.json"


def rebind(work: Path, manifest: Path, apply: bool) -> None:
    """Run the recorded program on the new example and bind the recording to its inputs."""
    from application_test_lab.guided_tour.io_utils import digest
    from application_test_lab.guided_tour.project_code_evidence import (
        inspect_delivery, prepare_code_task, verify_outputs, verify_unchanged,
    )
    from application_test_lab.guided_tour.saved_project import copy_snapshot

    descriptor, snapshot = copy_snapshot(manifest, work)
    _task, hashes = prepare_code_task(inspect_delivery(descriptor, snapshot["cv_records"]))
    recording = json.loads(RECORDING.read_bytes())
    (work / "main.py").write_bytes(recording["program"].encode())
    subprocess.run([sys.executable, "main.py"], cwd=work, check=True, timeout=120)
    verify_unchanged(work, hashes)
    verify_outputs(work, snapshot["cv_records"])
    if apply:
        recording["inputs"] = {"source_manifest_sha256": digest(manifest.read_bytes()), "files": hashes}
        data = write_json(RECORDING, recording)
        write_json(RECORDING.with_name("project-code-manifest.json"), {
            "format": recording["format"], "file": RECORDING.name,
            "size_bytes": len(data), "sha256": digest(data)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("work", type=Path, help="empty or new folder for the intermediate files")
    parser.add_argument("--apply", action="store_true", help="replace the bundled example and its recording")
    options = parser.parse_args()
    work = options.work.resolve()
    if work.exists() and any(work.iterdir()):
        parser.error(f"the work folder is not empty: {work}")
    manifest = refresh(work, options.apply)
    rebind(work / "code", manifest, options.apply)
    print(f"{'Applied' if options.apply else 'Prepared'}: {manifest}")


if __name__ == "__main__":
    main()
