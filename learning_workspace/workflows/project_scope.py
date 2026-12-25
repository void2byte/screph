"""Project scope.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from PySide6.QtCore import QCoreApplication

from learning_data import (
    DatasetDraftInspectionError,
    UnsupportedDatasetDraftSchemaError,
    inspect_dataset_draft,
)
from project_core import ArtifactStore, ProjectPathService
from training_experiments.run_control import RunControlStore, RunState
from utils.app_paths import get_runtime_file

from ..dataset_choice import DatasetChoice
from ..canvas_training_lineage import CanvasTrainingScope

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def project_operation_blocker(
    workspace: LearningWorkspaceCoordinator,
    operation: str,
    project_path: str,
) -> str | None:
    """Return a GUI blocker while a detached attempt owns this project scope."""

    if operation not in {"move", "rename", "delete"}:
        return None
    requested_path = Path(project_path).expanduser().resolve(strict=True)
    payload = json.loads(requested_path.read_text(encoding="utf-8"))
    project_info = payload.get("project_info") if isinstance(payload, dict) else None
    project_id = (
        str(project_info.get("project_id") or "").strip()
        if isinstance(project_info, dict)
        else ""
    )
    try:
        identity = f"project-{UUID(project_id)}"
    except (TypeError, ValueError):
        return None

    current_path = str(
        getattr(workspace._canvas_controller, "current_project_file_path", "") or ""
    ).strip()
    if (
        workspace._workspace_root_override is not None
        and current_path
        and requested_path == Path(current_path).expanduser().resolve(strict=False)
    ):
        scope_root = workspace._scope_root
    else:
        scope_root = (
            ProjectPathService(get_runtime_file()).managed_projects_root
            / identity
            / "learning"
        )
    if scope_root is None:
        return None
    run_root = scope_root / "run_work"
    if not run_root.is_dir():
        return None
    for control_path in run_root.glob("*/control.sqlite3"):
        try:
            snapshot = RunControlStore.open(control_path).snapshot()
        except Exception:
            return QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Нельзя проверить состояние обучения этого проекта. "
                "Откройте проект и восстановите журнал запуска перед изменением пути.",
            )
        if not snapshot.is_terminal and snapshot.run_state is not RunState.INTERRUPTED:
            return QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Нельзя изменить путь проекта, пока выполняется обучение "
                "({run_id}). Дождитесь завершения или отмените запуск. "
                "Экспорт снимка доступен в панели обучения.",
            ).format(run_id=snapshot.run_id)
    return None


def project_scope_identity(workspace: LearningWorkspaceCoordinator) -> str:
    if workspace._workspace_root_override is not None:
        return "workspace-override"
    data_manager = getattr(workspace._canvas_controller, "data_manager", None)
    project_id = str(getattr(data_manager, "current_project_id", "") or "").strip()
    try:
        canonical_project_id = str(UUID(project_id))
    except (AttributeError, TypeError, ValueError) as error:
        raise RuntimeError("Learning requires the current Screph project_id") from error
    return f"project-{canonical_project_id}"


def project_map_scope(workspace: LearningWorkspaceCoordinator) -> CanvasTrainingScope | None:
    data_manager = getattr(workspace._canvas_controller, "data_manager", None)
    try:
        project_id = str(UUID(str(getattr(data_manager, "current_project_id", ""))))
    except (TypeError, ValueError):
        return None
    # A project's Learning history exists even before its tab is opened. Do not
    # initialize stores or create the directory just to resolve map input.
    root = workspace._workspace_root_override
    if root is None:
        root = (ProjectPathService(get_runtime_file()).managed_projects_root
                / f"project-{project_id}" / "learning")
    return CanvasTrainingScope(project_id, root / "artifacts", root / "run_work",
                               workspace_override=workspace._workspace_root_override is not None)


def ensure_project_scope(
    workspace: LearningWorkspaceCoordinator, *, open_canvas_sample: bool = True
) -> None:
    identity = workspace._project_scope_identity()
    if workspace._scope_root is not None and identity == workspace._scope_identity:
        return
    if workspace._workspace_root_override is not None:
        root = workspace._workspace_root_override
    else:
        root = (
            ProjectPathService(get_runtime_file()).managed_projects_root
            / identity
            / "learning"
        )
    root.mkdir(parents=True, exist_ok=True)
    (root / "datasets").mkdir(exist_ok=True)
    artifact_root = root / "artifacts"
    artifact_root.mkdir(exist_ok=True)
    if workspace._scope_identity != identity:
        workspace._handoff_classes.clear()
    workspace._scope_identity = identity
    workspace._scope_root = root.resolve(strict=True)
    workspace._artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    workspace._create_training_controller()
    workspace._refresh_dataset_choices(open_canvas_sample=open_canvas_sample)


def claim_invalid_dataset_warning(
    workspace: LearningWorkspaceCoordinator, database: Path
) -> bool:
    warning_key = database.resolve(strict=False).as_posix().casefold()
    if warning_key in workspace._warned_invalid_dataset_paths:
        return False
    workspace._warned_invalid_dataset_paths.add(warning_key)
    return True


def show_invalid_dataset_status(
    workspace: LearningWorkspaceCoordinator, message: str
) -> None:
    workspace._main_window.statusBar().showMessage(str(message), 20000)


def discover_datasets(
    workspace: LearningWorkspaceCoordinator,
) -> tuple[DatasetChoice, ...]:
    if workspace._scope_root is None:
        return ()
    choices: list[DatasetChoice] = []
    for database in sorted(
        (workspace._scope_root / "datasets").glob("*/draft.sqlite3"),
        key=lambda path: path.as_posix().casefold(),
    ):
        try:
            identity = inspect_dataset_draft(database)
        except UnsupportedDatasetDraftSchemaError as error:
            if workspace._claim_invalid_dataset_warning(database):
                logger.warning(
                    "Unsupported Learning draft ignored: %s (%s)",
                    database,
                    error,
                )
                workspace._show_invalid_dataset_status(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Датасет «{name}» пропущен: схема {found} не "
                        "поддерживается; требуется {expected}. Автоматическая "
                        "миграция отключена — создайте датасет заново.",
                    ).format(
                        name=error.name,
                        found=error.found_version,
                        expected=error.expected_version,
                    ),
                )
            continue
        except DatasetDraftInspectionError as error:
            if workspace._claim_invalid_dataset_warning(database):
                logger.warning(
                    "Invalid Learning draft ignored: %s (%s)",
                    database,
                    error,
                )
                workspace._show_invalid_dataset_status(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Датасет из папки «{name}» пропущен: его формат "
                        "повреждён или не поддерживается.",
                    ).format(name=database.parent.name),
                )
            continue
        except Exception:
            if workspace._claim_invalid_dataset_warning(database):
                logger.exception("Invalid Learning draft ignored: %s", database)
                workspace._show_invalid_dataset_status(
                    QCoreApplication.translate(
                        "LearningWorkspaceCoordinator",
                        "Датасет из папки «{name}» пропущен из-за внутренней "
                        "ошибки. Подробности записаны в журнал.",
                    ).format(name=database.parent.name)
                )
            continue
        choices.append(
            DatasetChoice(
                database_path=str(database.resolve(strict=True)),
                draft_id=identity.draft_id,
                name=identity.name,
                task_ref=identity.task_ref,
                description=identity.description,
                is_correction=identity.parent_version_ref is not None,
                correction_sample_count=identity.correction_sample_count,
            )
        )
    return tuple(sorted(choices, key=lambda item: item.name.casefold()))


def refresh_dataset_choices(
    workspace: LearningWorkspaceCoordinator,
    *,
    preferred_path: str = "",
    open_canvas_sample: bool = True,
) -> None:
    choices = workspace._discover_datasets()
    workspace._dataset_choices = choices
    selected = preferred_path or workspace._current_database_path
    workspace.classification_panel.set_dataset_choices(choices, current_path=selected)
    workspace.detection_panel.set_dataset_choices(choices, current_path=selected)
    workspace.segmentation_panel.set_dataset_choices(choices, current_path=selected)
    if selected and any(item.database_path == selected for item in choices):
        workspace._open_dataset(selected, open_canvas_sample=open_canvas_sample)
    elif choices:
        workspace._open_dataset(
            choices[0].database_path,
            open_canvas_sample=open_canvas_sample,
        )
    else:
        workspace._close_store()
        workspace._bind_store(None)
    workspace._sync_dataset_target()
