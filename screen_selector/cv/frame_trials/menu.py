"""Actions shared by the existing timeline and result-preview context menus."""
from PySide6.QtCore import QCoreApplication


def add_actions(menu, controller):
    actions = {}
    def add(key, label, name, enabled=True):
        action = menu.addAction(label)
        action.setObjectName(name)
        action.setEnabled(enabled)
        actions[action] = key
    try:
        count = len(controller.selected_indices())
        available = controller.can_start()
    except ValueError:
        count, available = 0, False
    add("run", QCoreApplication.translate(
        "controller", "Проверить текущую обработку на выбранных кадрах ({count})").format(count=count),
        "cvTrialRunSelectedFrames", available)
    add("all", QCoreApplication.translate("controller", "Пересчитать все изображения таймлайна"), "cvTrialRunAllFrames",
        bool(controller.host is not None and controller.host._state.frame_count) and not controller.is_running)
    add("save", QCoreApplication.translate("controller", "Сохранить результаты проверки"), "cvTrialSaveResults",
        bool(controller.run_id) and not controller.is_running and
        (not controller.editable or controller._run_generation == controller._draft_generation) and
        (not controller.pinned or not controller.pin_session.pending and controller.selected_result is not None))
    add("use", QCoreApplication.translate("controller", "Использовать настройки проверки"), "cvTrialUseConfiguration",
        controller.editable and not controller.is_running and
        controller.editor_scope.can_restore(allow_source_change=controller.pinned))
    add("clear", QCoreApplication.translate("controller", "Очистить результаты проверки"), "cvTrialClearResults",
        bool(controller.run_id) and not controller.is_running)
    add("leave", QCoreApplication.translate("controller", "Вернуться к обычному просмотру"),
        "cvTrialReturnToProcessing", controller.viewing)
    saved = menu.addMenu(QCoreApplication.translate("controller", "Открыть сохранённую проверку"))
    saved.setEnabled(not controller.is_running)
    try:
        manifests = controller.store.list_saved()
    except (ValueError, RuntimeError, OSError) as exc:
        controller.panel.metrics_label.setText(str(exc))
        manifests = []
    for manifest in manifests:
        metadata = manifest["metadata"]
        action = saved.addAction(QCoreApplication.translate("controller", "{mode} · {count} кадров · {id}").format(
            mode=metadata.get("mode", "CV"), count=len(metadata.get("indices", [])), id=manifest["run_id"][:8]))
        action.setObjectName("cvTrialOpen_" + manifest["run_id"])
        actions[action] = "open:" + manifest["run_id"]
    return actions
