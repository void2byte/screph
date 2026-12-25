from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys

import pytest

# Qt-free translation of message texts. Named in full, so that a package allowed to
# translate does not also gain the process ownership of screph_process.
MESSAGES_MODULE = "screph_process.messages"
PACKAGE_DEPENDENCY_ALLOWLIST = {
    "screph_process": set(),
    "project_core": {"schemas"},
    "visual_authoring": set(),
    "learning_data": {
        "project_core", "schemas", "visual_authoring", MESSAGES_MODULE,
    },
    "training_experiments": {
        "screph_process", "project_core", "schemas", "learning_data",
    },
}
# Training reads frozen dataset versions and value formats, never draft stores.
TRAINING_DATASET_CONTRACTS = {
    "learning_data": {
        "BinaryInstanceMask", "INSTANCE_MASK_FORMAT", "encode_instance_mask_transport",
    },
    "learning_data.canvas_lineage": {"CanvasDatasetVersion", "read_lineage_document"},
    "learning_data.contracts": {"require_valid_dataset_version"},
    "learning_data.dataset_version": {
        "FrozenTrainingView", "load_verified_dataset_version",
        "read_verified_jsonl", "resolve_frozen_training_view",
    },
}
TRAINING_ISOLATED_RUNTIME_FILES = {
    "candidate_runtime.py",
    "classification_worker.py",
    "detection_worker.py",
    "distributed_classification.py",
    "final_evaluation_worker.py",
    "ignite_training.py",
    "inference_worker.py",
    "mask_propagation.py",
    "prompt_segmentation.py",
    "ray_classification_qualification.py",
    "ray_classification_qualification_runner.py",
    "ray_classification_runner.py",
    "ray_preflight_runner.py",
    "sam2_mask_propagation.py",
    "sam2_mask_propagation_worker.py",
    "sam2_video_backend.py",
    "segmentation_worker.py",
    "ultralytics_detection_materialization.py",
    "ultralytics_detection_worker.py",
    "ultralytics_segmentation_materialization.py",
    "ultralytics_segmentation_worker.py",
    "ultralytics_training.py",
}
TRAINING_RUNTIME_BOUNDARY_FILES = {
    "training_experiments/run_control/recovery.py",
    "training_experiments/run_control/supervisor.py",
}


def _external_import_roots(
    package: str, *, optional_proposals_only: bool = False
) -> set[str]:
    roots: set[str] = set()
    for source_path in Path(package).rglob("*.py"):
        is_optional_proposals = (
            source_path == Path("learning_data/assistant_annotation/proposals.py")
        )
        if is_optional_proposals != optional_proposals_only:
            continue
        relative_path = source_path.as_posix()
        if package == "training_experiments" and (
            source_path.name in TRAINING_ISOLATED_RUNTIME_FILES
            or relative_path in TRAINING_RUNTIME_BOUNDARY_FILES
        ):
            continue
        tree = ast.parse(
            source_path.read_text(encoding="utf-8"), filename=str(source_path)
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.add(
                    node.module if node.module == MESSAGES_MODULE
                    else node.module.split(".", 1)[0]
                )
    return {
        root
        for root in roots
        if root.split(".", 1)[0] != package
        and root not in sys.stdlib_module_names
        and root != "__future__"
    }


@pytest.mark.parametrize("package", PACKAGE_DEPENDENCY_ALLOWLIST)
def test_learning_foundation_dependency_allowlist_is_exact(package):
    assert _external_import_roots(package) <= PACKAGE_DEPENDENCY_ALLOWLIST[package]


def test_training_imports_only_immutable_dataset_contracts():
    violations = []
    # Isolated workers included: they receive a frozen version as well.
    for source_path in Path("training_experiments").rglob("*.py"):
        tree = ast.parse(
            source_path.read_text(encoding="utf-8"), filename=str(source_path)
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {(alias.name, "*") for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = {(node.module, alias.name) for alias in node.names}
            else:
                continue
            violations.extend(
                f"{source_path.as_posix()} -> {module}.{name}"
                for module, name in sorted(names)
                if module.split(".", 1)[0] == "learning_data"
                and name not in TRAINING_DATASET_CONTRACTS.get(module, set())
            )
    assert violations == []


def test_optional_annotation_proposal_dependencies_are_confined():
    assert _external_import_roots(
        "learning_data", optional_proposals_only=True
    ) <= {"visual_authoring", "jsonschema", "numpy"}


def test_training_sdk_imports_are_confined_to_isolated_runtime_modules():
    sdk_roots = {
        "PIL",
        "ignite",
        "torch",
        "torchvision",
        "ultralytics",
        "pycocotools",
    }
    for source_path in Path("training_experiments").rglob("*.py"):
        tree = ast.parse(
            source_path.read_text(encoding="utf-8"), filename=str(source_path)
        )
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.add(node.module.split(".", 1)[0])
        if roots.intersection(sdk_roots):
            assert source_path.name in TRAINING_ISOLATED_RUNTIME_FILES


def test_learning_foundation_imports_headlessly_in_fresh_interpreter():
    script = """
import json
import sys
sys.path.insert(0, '.')
import screph_process
import project_core
import learning_data
import training_experiments
import training_experiments.run_control
import training_experiments.run_control.worker_process
banned = {'PySide6', 'cv2', 'torch', 'torchvision', 'ultralytics', 'numpy'}
banned.update({
    'screph_process.linux_scope',
    'screph_process.linux_scope_recovery_native',
    'screph_process.linux_process_identity_native',
    'screph_process.windows_process_tree',
    'screph_process.windows_process_tree_native',
    'screph_process.windows_job',
})
print(json.dumps(sorted(banned.intersection(sys.modules))))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
    )
    assert completed.stdout.strip() == "[]"


def test_learning_python_packages_do_not_shadow_common_third_party_names():
    assert not Path("datasets").exists()
    assert not Path("workbench").exists()
    # The tracked directory of standalone studies is not an importable package.
    assert not Path("experiments.py").exists()
    assert not Path("experiments/__init__.py").exists()


def test_gate_b_has_one_artifact_store_and_one_artifact_record_owner():
    assert not Path("screen_selector/selector/persistence/artifact_store.py").exists()
    selector_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in Path("screen_selector").rglob("*.py")
    )
    assert "selector.persistence.artifact_store" not in selector_sources
    assert "class ArtifactRecord" not in Path(
        "screen_selector/cv/result_store/contracts.py"
    ).read_text(encoding="utf-8")
    storage_source = Path("project_core/storage.py").read_text(encoding="utf-8")
    for legacy_alias in ("get_blob_path", "has_blob", "put_bytes", "put_json"):
        assert f"def {legacy_alias}" not in storage_source
    assert "normalize_artifact_ref" not in selector_sources
    assert "def make_artifact_ref" not in selector_sources
    assert "def parse_artifact_ref" not in selector_sources
    assert "def is_artifact_ref" not in selector_sources
    digest_authorities = tuple(
        path
        for path in (
            *Path("project_core").rglob("*.py"),
            *Path("learning_data").rglob("*.py"),
            *Path("training_experiments").rglob("*.py"),
        )
        if "_DIGEST_PATTERN =" in path.read_text(encoding="utf-8")
    )
    assert digest_authorities == (Path("project_core/validation.py"),)


def test_gate_b_reuses_core_os_lock_and_neutral_project_paths():
    result_adapter = Path(
        "screen_selector/selector/persistence/result_project_adapter.py"
    ).read_text(encoding="utf-8")
    document_adapter = Path(
        "screen_selector/selector/persistence/agent_documents/builder.py"
    ).read_text(encoding="utf-8")
    assert "def _exclusive_lock" not in result_adapter
    assert "def _projection_lock" not in document_adapter
    assert "AdvisoryFileLock" in result_adapter
    assert "AdvisoryFileLock" in document_adapter

    selector_sources = "\n".join(
        Path(source).read_text(encoding="utf-8")
        for source in (
            "screen_selector/selector/actions.py",
            "screen_selector/selector/app.py",
            "screen_selector/tray/app.py",
            "screen_selector/selector/ui/canvas/controller.py",
        )
    )
    assert "automation_runtime/project" not in selector_sources.replace("\\", "/")
    assert "ProjectPathService" in selector_sources

    automation_projects = Path(
        "automation_runtime/manager_gui/gui_automation/projects.py"
    ).read_text(encoding="utf-8")
    assert "def _find_project_json" not in automation_projects
    assert "get_runtime_file" not in automation_projects
