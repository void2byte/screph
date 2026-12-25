"""Verified ROS program/intent projections for the common Code handoff owner.

No editor, ROS SDK, model dispatch or source regeneration is performed here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .project_input import read_project_binding, frozen_project_config
from .save_strategy import INVENTORY_REF, MAX_BYTES, _read, declared_saved_ros_files
from screph_process.messages import translate

INTENT_REF = "ROS_PROGRAM_INTENT.json"
PRIMARY = "src/screph_cv_node/screph_cv_node/node.py"


def open_saved_ros_result_code(canonical_path, workspace_root, *, settings_manager=None, parent=None):
    """Explicit Open Result: inspect the published node, never dispatch a task."""
    target = saved_ros_code_target(canonical_path, workspace_root, verify_workspace=True)
    if target is None or target["readiness"] != "ready":
        raise ValueError(translate(
            "RosMessages",
            "Готовый узел ROS ещё не создан. Сохраните проект с исполняемой обработкой.",
        ))
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    return open_codegen_workspace_file(Path(workspace_root), Path(workspace_root) / target["primary_file"],
                                       project_json=Path(canonical_path), settings_manager=settings_manager, parent=parent)


def saved_ros_code_target(canonical_path, workspace_root, *, verify_workspace=False):
    """Return a finite published target, or None when no ROS output was selected."""
    from screen_selector.selector.persistence.cv_code_delivery import safe_delivery_path
    canonical = Path(canonical_path).absolute()
    if not safe_delivery_path(canonical.parent, INVENTORY_REF).exists():
        return None
    resources = {item.target_ref: item for item in declared_saved_ros_files(canonical)}
    binding = read_project_binding(canonical)
    root = Path(workspace_root).absolute()
    # Editing Code does not invalidate target selection. Only initial exact
    # publication inspection requires the editable copy to remain pristine.
    if verify_workspace:
        for ref, item in resources.items():
            path = safe_delivery_path(root, ref)
            if hashlib.sha256(_read(path, MAX_BYTES)).hexdigest() != item.expected_sha256:
                raise ValueError("ROS Code workspace differs from the saved output; rebuild explicitly")
    if "ROS_PACKAGE.json" in resources:
        receipt = json.loads(_read(resources["ROS_PACKAGE.json"].source, MAX_BYTES))
        manifests = [ref for ref in resources if ref.endswith("/package_manifest.json")]
        if len(manifests) != 1:
            raise ValueError("Ambiguous ROS package manifest")
        manifest = json.loads(_read(resources[manifests[0]].source, MAX_BYTES))
        package = manifest["package_name"]
        primary = f"src/{package}/{package}/node.py"
        if primary not in resources or receipt["project_id"] != binding["project_id"]:
            raise ValueError("ROS package target identity mismatch")
        readiness = "ready"
    elif INTENT_REF in resources:
        intent = json.loads(_read(resources[INTENT_REF].source, MAX_BYTES))
        if (intent.get("schema") != "screph.ros.program-intent.v1"
                or intent.get("readiness") != "not_generated"
                or intent.get("binding_sha256") != binding["binding_sha256"]):
            raise ValueError("ROS intent identity mismatch")
        package, primary, readiness = "screph_cv_node", PRIMARY, "intent"
    else:
        raise ValueError("ROS output contains neither a program nor an explicit authoring intent")
    safe_delivery_path(root, primary)
    return {"target_id": "ros2", "readiness": readiness, "primary_file": primary,
            "package_name": package, "files": sorted(resources),
            "program_config": {"node_input": binding["input"], "domain_id": binding["domain_id"], **binding["program"]},
            "binding_sha256": binding["binding_sha256"], "input_digest": binding["input_sha256"]}


def _prepare_intent(project_path, config):
    from screen_selector.selector.persistence.current_project_lock import current_project_lock
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
    from .save_strategy import _publish_program_files, _json
    with current_project_lock(project_path):
        canonical = Path(project_path).absolute()
        config = frozen_project_config(canonical, config, _lock_held=True)
        binding = read_project_binding(canonical)
        delivery = load_cv_project_delivery(canonical)
        sources = delivery.read_source_files()
        if any(json.loads(sources[row["manifest_ref"]]).get("draft") is False for row in delivery.index["subjects"]):
            raise ValueError("Executable CV is available; prepare its exact ROS package instead")
        intent = {"schema": "screph.ros.program-intent.v1", "readiness": "not_generated",
                  "project_id": binding["project_id"], "canonical_sha256": delivery.index["canonical_sha256"],
                  "binding_sha256": binding["binding_sha256"], "program_config": {
                      "node_input": binding["input"], "domain_id": binding["domain_id"], **binding["program"]},
                  "primary_file": PRIMARY}
        files = {INTENT_REF: _json(intent), "ROS_PACKAGE.md": (
            "# Задание на программу ROS 2\n\n"
            "Готовый исполняемый узел ещё не создан: сохранённого исполняемого CV нет. "
            "Используйте аннотации, роли и проверенные настройки ROS_PROGRAM_INTENT.json "
            "для разработки программы. Не считайте предполагаемый node.py существующим файлом.\n"
            "Вход обработки — изображение; источники задаются сохранённым контрактом. "
            "ROS SDK принадлежит внешней среде. Готовность и запуск подтвердите отдельно.\n"
        ).encode("utf-8")}
        return _publish_program_files(canonical, delivery, config, files, (), None, binding["binding_sha256"])


def prepare_ros_handoff_source(context, handler):
    """Explicit Code: exact executable package, otherwise a truthful finite intent."""
    from screen_selector.selector.application.project_job_runner import run_project_job
    from screen_selector.selector.persistence.save_strategies import BasicSaveStrategy
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
    from .save_strategy import Ros2SaveStrategy, _profile
    from PySide6.QtCore import QCoreApplication

    def available():
        delivery = load_cv_project_delivery(context.json_path)
        sources = delivery.read_source_files()
        return any(json.loads(sources[row["manifest_ref"]]).get("draft") is False
                   for row in delivery.index["subjects"])
    if run_project_job(available, label=QCoreApplication.translate("Ros2SaveStrategy", "Проверка сохранённой обработки…")):
        return Ros2SaveStrategy().prepare_project(context, handler)
    if not BasicSaveStrategy().prepare_project(context, handler):
        return False
    config = _profile(getattr(handler.main_window_ref, "settings_manager", None))
    run_project_job(lambda: _prepare_intent(context.json_path, config),
                    label=QCoreApplication.translate("Ros2SaveStrategy", "Подготовка задания ROS для Code…"))
    return True
