"""Resolve published primary-model status on explicit inspector navigation."""

from PySide6.QtCore import QCoreApplication


def dataset_model_status(main_window, binding):
    from training_experiments.dataset_model_resolution import resolve_dataset_model

    workspace = getattr(main_window, "learning_workspace", None)
    root = getattr(workspace, "scope_root", None)
    try:
        resolution = resolve_dataset_model(
            artifact_root=root / "artifacts" if root is not None else None,
            dataset_id=binding["dataset_id"],
            task_ref=binding["task_ref"],
        )
    except (ValueError, KeyError, OSError):
        return QCoreApplication.translate(
            "DatasetModelStatus", "Не удалось проверить опубликованную модель"
        )
    status = resolution["status"]
    if status == "model_selected":
        return QCoreApplication.translate(
            "DatasetModelStatus", "Основная модель выбрана: {name}"
        ).format(name=resolution["model_id"])
    if status == "no_matching_active_model":
        return QCoreApplication.translate(
            "DatasetModelStatus", "Выберите основную модель этого датасета"
        )
    if status == "model_not_enabled":
        return QCoreApplication.translate(
            "DatasetModelStatus", "Основная модель не включена в итоговую программу"
        )
    return QCoreApplication.translate(
        "DatasetModelStatus", "Ожидает обучения основной модели"
    )
