"""Validate live CV project delivery without reaching back into GUI state."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path
import shutil
from uuid import uuid4

import cv2

from screen_selector.cv.code_export import (
    capture_project_subjects, create_verification, generate_bundle,
)
from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader


def _materialize_demo_runner(project: Path) -> None:
    from runtime.native_payload import ABI_GUARD_SOURCE, payload_files, stage_payload

    files = payload_files("demo-worker")
    if files is None:
        shutil.copyfile(Path(__file__).parent / "assets" / "cv_workflow_runner.py", project / "run_demo.py")
        return
    if "cv_workflow_runner.cpython-312-x86_64-linux-gnu.so" not in files:
        raise RuntimeError("Native CV demo runner inventory is invalid")
    stage_payload("demo-worker", project / "_cv_demo_native")
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    (project / "run_demo.py").write_text(
        ABI_GUARD_SOURCE.decode("utf-8") + "from pathlib import Path\nimport hashlib\nimport sys\n"
        "root = Path(__file__).resolve().parent\n"
        f"expected = {expected!r}\n"
        "for name, digest in expected.items():\n"
        "    if hashlib.sha256((root / '_cv_demo_native' / name).read_bytes()).hexdigest() != digest:\n"
        "        raise RuntimeError('Delivered native demo dependency digest mismatch: ' + name)\n"
        "sys.path.insert(0, str(root / '_cv_demo_native'))\n"
        "from cv_workflow_runner import main\nmain(root)\n",
        encoding="utf-8",
    )


def prepare_verifications(descriptor, source_image, python_executable, output, records, provenance):
    package = ProjectPackageReader().read(str(descriptor))
    if not package.ok:
        raise RuntimeError(f"Saved project cannot be reopened: {package.error}: {package.error_detail}")
    subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
    by_run = {record["run_id"]: record for record in records}
    if {subject.source_binding["run_id"] for subject in subjects} != set(by_run):
        raise RuntimeError("Saved project did not preserve exactly the applied CV runs")
    services, methods = [], []
    for subject in subjects:
        record = by_run[subject.source_binding["run_id"]]
        if subject.source_binding["shape"] != list(source_image.shape):
            raise RuntimeError("Code delivery lost the canonical source image dimensions")
        if subject.source_binding["roi"] != record["roi"]:
            raise RuntimeError("Code delivery changed the selected ROI")
        bundle = generate_bundle(subject)
        if not bundle.ready:
            raise RuntimeError(f"Applied processing operation cannot be exported: {bundle.issues}")
        candidate = descriptor.parent / "cv_methods" / bundle.manifest["package_name"]
        services.append(create_verification(
            subject, bundle, {"original-image": source_image},
            python_executable=python_executable, work_directory=output,
            candidate_directory=candidate,
        ))
        methods.append({
            "case": record["case"], "module": f"cv_methods.{bundle.manifest['package_name']}.pipeline",
            "subject_id": subject.subject_id, "roi": record["roi"],
            "expected_mask_sha256": record["mask_sha256"],
        })
    # This program depends only on the delivered project, NumPy and OpenCV.
    _materialize_demo_runner(descriptor.parent)
    if not cv2.imwrite(str(descriptor.parent / "original.png"), source_image):
        raise RuntimeError("Could not include the original image in the delivered project")
    (descriptor.parent / "demo-inputs.json").write_text(json.dumps({
        "image": "original.png", "provenance": provenance, "methods": methods,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (descriptor.parent / "WORKFLOW_DEMO.md").write_text(
        "# CV workflow demo\n\n"
        "Run `python run_demo.py` with NumPy and OpenCV installed. "
        "The program imports only the delivered `cv_methods` packages, processes "
        "`original.png`, and writes masks and `demo-output/summary.json`. "
        "Every mask must exactly match the live Screph result captured during authoring. "
        "Image provenance and the applied method bindings are in `demo-inputs.json`.\n",
        encoding="utf-8",
    )
    return services


def prepare_demo_execution(descriptor, python_executable):
    from ide_interaction.codegen.final_code_execution import FinalCodeExecutionService
    from runtime.process_host import ProcessLaunchSpec, ProcessSubjectRef

    entry = descriptor.parent / "run_demo.py"
    digest = "sha256:" + hashlib.sha256(entry.read_bytes()).hexdigest()
    return FinalCodeExecutionService(ProcessLaunchSpec(
        launch_id="cv-live-demo-" + uuid4().hex, executable=str(python_executable),
        argv=("-I", str(entry)), cwd=str(descriptor.parent),
        subject=ProcessSubjectRef("cv-live-demo", digest, str(entry), digest),
        inherited_environment=("SystemRoot", "WINDIR", "TEMP", "TMP"),
        timeout_seconds=30, stop_grace_seconds=2.0,
    ))


def verify_delivered_methods(services, demo_execution):
    reports = []
    for service in services:
        report = service.run()
        if report["status"] != "passed":
            raise RuntimeError(f"Delivered CV code failed equivalence: {report['report_path']}")
        reports.append({
            "subject_id": report["subject_id"], "status": report["status"],
            "report_path": report["report_path"], "source_binding": report["source_binding"],
            "ports": report["inputs"][0]["ports"],
        })
    try:
        demo_execution.start()
        snapshot = demo_execution.wait_terminal(timeout=45)
        if snapshot.state != "completed":
            raise RuntimeError(f"Delivered demo differs from the live GUI: {snapshot.stderr.tail}")
    finally:
        demo_execution.close(timeout_seconds=10)
    return reports
