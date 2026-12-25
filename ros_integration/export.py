"""Prepare a fresh Code workspace; canonical projects and existing code stay owned."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from dataclasses import replace

from .settings_schema import RosConfig


def _json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _skill_files():
    from runtime.agent_skills.packages import builtin_entries, verified_text
    entries, errors = builtin_entries()
    entry = next((entry for entry in entries if entry.name == "ros2-codegen"), None)
    if entry is None:
        raise ValueError("ros_codegen_skill_unavailable")
    files = {}
    for relative, expected in entry.files.items():
        verified_text(entry, relative)
        # Keep exact bytes, including the CRLF license text, in native project skills.
        data = (Path(entry.path).parent / relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("ros_codegen_skill_changed")
        files[f".agents/skills/ros2-codegen/{relative}"] = data
    # External libraries can verify the same resource inventory; this is authored
    # knowledge, not a copy of Screph's personal account or access preferences.
    manifest = Path(entry.path).parent / "screph-specialization.json"
    files[".agents/skills/ros2-codegen/screph-specialization.json"] = manifest.read_bytes()
    return files


def _code_subject_id(config: RosConfig, delivery, sources: dict[str, bytes]) -> str:
    """Resolve the selected canonical object to its exact delivered CV run."""
    if not config.subject_id:
        if config.code_subject_id:
            raise ValueError("ros_unknown_cv_subject")
        return ""
    from screen_selector.selector.persistence.project_location import read_project_document

    project, digest = read_project_document(Path(config.project_path))
    if digest != delivery.index["canonical_sha256"]:
        raise ValueError("ros_project_changed_during_export")
    selected = [row for row in project.get("gui_elements", ())
                if isinstance(row, dict)
                and config.subject_id in (row.get("id"), row.get("uuid_val"))]
    subjects = delivery.index["subjects"]
    if not selected and not config.code_subject_id:
        # Explicit Code subjects remain usable; they are a separate namespace
        # from the object ID/UUID used by the live saved-project evaluator.
        matches = [item["subject_id"] for item in subjects
                   if item["subject_id"] == config.subject_id]
    elif len(selected) == 1:
        from .code_subjects import matching_code_subjects
        matches = [item["id"] for item in matching_code_subjects(
            project, delivery, sources, config.subject_id)]
    else:
        matches = []
    if config.code_subject_id:
        if matches.count(config.code_subject_id) != 1:
            raise ValueError("ros_unknown_cv_code_subject")
        return config.code_subject_id
    if len(matches) > 1:
        raise ValueError("ros_cv_code_subject_required")
    if len(matches) != 1:
        raise ValueError("ros_unknown_cv_subject")
    return matches[0]


def export_code_workspace(config: RosConfig, destination: str | Path) -> dict:
    """Explicit export works at all levels and never requires or launches ROS."""
    if not isinstance(config, RosConfig):
        raise ValueError("Expected RosConfig")
    from .node_input import configured_input, input_digest
    from .project_input import frozen_project_config, read_project_input, read_project_binding
    if config.project_path:
        config = frozen_project_config(config.project_path, config)
        frozen_binding_sha = read_project_binding(config.project_path)["binding_sha256"]
    if config.code_subject_id and not config.project_path:
        raise ValueError("ros_unknown_cv_code_subject")
    target = Path(destination).expanduser().absolute()
    if target.exists() or target.is_symlink():
        raise ValueError("ros_workspace_must_be_new")
    parent = target.parent.resolve(strict=True)
    if not parent.is_dir() or not target.name:
        raise ValueError("ros_workspace_parent_unavailable")
    target = parent / target.name
    files = _skill_files()
    profile = {"schema": "screph.ros.target.v1", "domain_id": config.domain_id,
               "input_topic": config.input_topic, "image_topic": config.image_topic,
               "result_topic": config.result_topic, "qos": config.qos, "output_qos": config.output_qos,
               "subject_id": config.subject_id, "ros_distribution": None,
               "target_os": None, "target_python": None,
               "image_type": "sensor_msgs/msg/Image", "observation_type": "std_msgs/msg/String"}
    profile["node_input"] = configured_input(config)
    profile["node_input_sha256"] = input_digest(profile["node_input"])
    delivery = None
    if config.project_path:
        from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
        delivery = load_cv_project_delivery(config.project_path)
        if delivery.mode != "code":
            raise ValueError("ros_requires_saved_cv_source_delivery")
        subjects = delivery.index["subjects"]
        sources = delivery.read_source_files()
        profile["cv_code_subject_id"] = _code_subject_id(config, delivery, sources)
        files.update(sources)
        files["SCREPH_CV_EXPORT.json"] = _json({
            "schema": "screph.ros.code-materials.v1",
            "project_id": delivery.index["project_id"],
            "canonical_sha256": delivery.index["canonical_sha256"],
            "generation_id": delivery.index["generation_id"],
            "subjects": subjects, "requirements": delivery.index["requirements"],
            "verification_status": "not_verified",
        })
    files["ros_target.json"] = _json(profile)
    files["AGENTS.md"] = (
        "# ROS 2 workspace\n\n"
        "Для задачи интеграции ROS используйте $ros2-codegen из .agents/skills/ros2-codegen.\n"
        "Начните с START_HERE.md и ros_target.json. Предоставленные CV-исходники сохраняют\n"
        "точную сохранённую обработку; результат её переноса проверяется отдельно.\n"
        "Никакие файлы здесь не разрешают запуск или управление оборудованием сами по себе.\n"
    ).encode("utf-8")
    files["START_HERE.md"] = (
        "# Материалы внешней ROS 2-программы\n\n"
        "Этот каталог подготовлен Screph для кодового агента. Генерация не запускала ROS,\n"
        "CV или модель. Откройте .agents/skills/ros2-codegen/SKILL.md; references/assets\n"
        "лежат рядом. ros_target.json содержит явно выбранные topics/domain/QoS; null\n"
        "значения целевой среды нужно определить из задачи пользователя.\n\n"
        + ("SCREPH_CV_EXPORT.json и cv_methods/ содержат точную сохранённую CPU/frame\n"
           "поставку. Применяйте её declared shape/ROI/entrypoint без переписывания алгоритма.\n"
           "subject_id — выбранный объект; cv_code_subject_id — его ключ в CV_METHODS.\n"
           if delivery else "CV-проект не выбран: сначала получите его сохранённую Code-поставку\n"
           "либо model deployment через существующий Handoff; не выдумывайте алгоритм.\n")
        + "\nОбученные модели и их веса этот экспорт не копирует. Для них используется\n"
        "штатный ml_model_deployment_index и явно включённые assets.\n"
        "Это материалы для создания программы; готовый ament package создаёт Code.\n"
    ).encode("utf-8")
    if len(files) > 600 or sum(len(data) for data in files.values()) > 70 * 1024 * 1024:
        raise ValueError("ros_workspace_export_too_large")
    files["screph-ros-export.json"] = _json({
        "schema": "screph.ros.workspace.v1",
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())},
    })
    with tempfile.TemporaryDirectory(prefix=".screph-ros-", dir=parent) as temporary:
        stage = Path(temporary)
        for relative, data in files.items():
            parts = relative.replace("\\", "/").split("/")
            if any(p in {"", ".", ".."} or ":" in p for p in parts):
                raise ValueError("ros_unsafe_export_path")
            path = stage.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        if delivery is not None:
            fresh = load_cv_project_delivery(config.project_path)
            if fresh.index_sha256 != delivery.index_sha256:
                raise ValueError("ros_project_changed_during_export")
            if read_project_binding(config.project_path)["binding_sha256"] != frozen_binding_sha:
                raise ValueError("ros_input_changed_during_export")
        if target.exists() or target.is_symlink():
            raise ValueError("ros_workspace_must_be_new")
        os.rename(stage, target)
    return {"path": str(target), "files": len(files), "cv_included": delivery is not None,
            "status": "materials_ready"}
