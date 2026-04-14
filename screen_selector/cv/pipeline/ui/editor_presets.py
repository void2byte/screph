from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from ..persistence import (
    delete_user_pipeline_preset,
    export_pipeline_presets,
    get_builtin_pipeline_presets,
    import_pipeline_presets,
    load_last_preset_name,
    load_user_pipeline_presets,
    save_last_preset_name,
    save_pipeline_spec,
    save_user_pipeline_preset,
)

logger = logging.getLogger(__name__)


def reload_presets(editor) -> None:
    editor.preset_box.blockSignals(True)
    try:
        editor.preset_box.clear()
        editor.preset_box.addItem(editor.tr("Текущий"), None)

        builtin = get_builtin_pipeline_presets()
        for name in sorted(builtin.keys()):
            editor.preset_box.addItem(f"★ {name}", {"name": name, "builtin": True})

        user = load_user_pipeline_presets(editor._panel)
        for name in sorted(user.keys()):
            editor.preset_box.addItem(name, {"name": name, "builtin": False})
    finally:
        editor.preset_box.blockSignals(False)


def try_restore_last_preset(editor) -> None:
    last_name = load_last_preset_name(editor._panel)
    if not last_name:
        return
    for index in range(editor.preset_box.count()):
        data = editor.preset_box.itemData(index)
        if isinstance(data, dict) and data.get("name") == last_name:
            editor.preset_box.setCurrentIndex(index)
            apply_preset_data(editor, data, silent=True)
            return


def get_selected_preset_data(editor) -> Optional[Dict[str, Any]]:
    data = editor.preset_box.currentData()
    return data if isinstance(data, dict) else None


def apply_preset_data(editor, data: Dict[str, Any], silent: bool = False) -> None:
    preset_name = str(data.get("name") or "").strip()
    if not preset_name:
        return
    presets = (
        get_builtin_pipeline_presets()
        if bool(data.get("builtin", False))
        else load_user_pipeline_presets(editor._panel)
    )
    spec = presets.get(preset_name)
    if not spec:
        return
    editor.set_spec(spec, silent=silent)
    save_last_preset_name(editor._panel, preset_name)
    if silent:
        save_pipeline_spec(editor._panel, editor._spec)


def set_preset_current(editor) -> None:
    editor.preset_box.blockSignals(True)
    try:
        editor.preset_box.setCurrentIndex(0)
    finally:
        editor.preset_box.blockSignals(False)
    try:
        save_last_preset_name(editor._panel, "")
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to clear last preset name", exc_info=exc)


def save_current_preset(editor) -> None:
    name, ok = QInputDialog.getText(
        editor,
        editor.tr("Сохранить пресет Pipeline"),
        editor.tr("Имя пресета:"),
    )
    if not ok:
        return
    preset_name = str(name or "").strip()
    if not preset_name:
        return

    if preset_name in get_builtin_pipeline_presets():
        QMessageBox.warning(
            editor,
            editor.tr("Нельзя сохранить"),
            editor.tr("Имя совпадает со встроенным пресетом."),
        )
        return

    existing = load_user_pipeline_presets(editor._panel)
    if preset_name in existing:
        result = QMessageBox.question(
            editor,
            editor.tr("Перезаписать пресет?"),
            editor.tr(
                "Пресет с таким именем уже существует. Перезаписать?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if result != QMessageBox.StandardButton.Yes:
            return

    save_user_pipeline_preset(editor._panel, preset_name, editor._spec)
    reload_presets(editor)
    for index in range(editor.preset_box.count()):
        data = editor.preset_box.itemData(index)
        if isinstance(data, dict) and data.get("name") == preset_name:
            editor.preset_box.setCurrentIndex(index)
            save_last_preset_name(editor._panel, preset_name)
            return


def delete_selected_preset(editor) -> None:
    data = get_selected_preset_data(editor)
    if not data:
        return
    if bool(data.get("builtin", False)):
        QMessageBox.information(
            editor,
            editor.tr("Нельзя удалить"),
            editor.tr("Встроенные пресеты удалить нельзя."),
        )
        return
    preset_name = str(data.get("name") or "").strip()
    if not preset_name:
        return
    result = QMessageBox.question(
        editor,
        editor.tr("Удалить пресет?"),
        editor.tr(f"Удалить пресет '{preset_name}'?"),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
    )
    if result != QMessageBox.StandardButton.Yes:
        return
    if delete_user_pipeline_preset(editor._panel, preset_name):
        reload_presets(editor)
        editor.preset_box.setCurrentIndex(0)
        save_last_preset_name(editor._panel, "")


def export_presets(editor) -> None:
    path, _ = QFileDialog.getSaveFileName(
        editor,
        editor.tr("Экспорт пресетов Pipeline"),
        "",
        "JSON (*.json);;All Files (*)",
    )
    if not path:
        return
    try:
        export_pipeline_presets(editor._panel, path, include_builtin=False)
    except Exception as exc:
        logger.debug("Pipeline editor presets: export failed path=%s", path, exc_info=exc)
        QMessageBox.warning(
            editor,
            editor.tr("Ошибка"),
            editor.tr("Не удалось экспортировать пресеты."),
        )


def import_presets(editor) -> None:
    path, _ = QFileDialog.getOpenFileName(
        editor,
        editor.tr("Импорт пресетов Pipeline"),
        "",
        "JSON (*.json);;All Files (*)",
    )
    if not path:
        return

    try:
        existing = load_user_pipeline_presets(editor._panel)
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to load existing user presets before import", exc_info=exc)
        existing = {}

    overwrite = False
    try:
        import json
        from pathlib import Path

        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and "presets" in data
            and isinstance(data["presets"], dict)
        ):
            data = data["presets"]
        if isinstance(data, dict):
            conflicts = [
                str(key).strip()
                for key in data.keys()
                if isinstance(key, str)
                and key.strip()
                and key.strip() in existing
                and key.strip() not in get_builtin_pipeline_presets()
            ]
            if conflicts:
                result = QMessageBox.question(
                    editor,
                    editor.tr("Импорт: конфликт имён"),
                    editor.tr(
                        "Некоторые пресеты уже существуют. Перезаписать существующие?"
                    ),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No
                    | QMessageBox.StandardButton.Cancel,
                )
                if result == QMessageBox.StandardButton.Cancel:
                    return
                overwrite = result == QMessageBox.StandardButton.Yes
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to inspect imported preset file for conflicts", exc_info=exc)

    try:
        stats = import_pipeline_presets(editor._panel, path, overwrite=overwrite)
    except Exception as exc:
        logger.debug("Pipeline editor presets: import failed path=%s overwrite=%s", path, overwrite, exc_info=exc)
        QMessageBox.warning(
            editor,
            editor.tr("Ошибка"),
            editor.tr("Не удалось импортировать пресеты."),
        )
        return

    reload_presets(editor)
    QMessageBox.information(
        editor,
        editor.tr("Импорт завершён"),
        editor.tr("Импортировано: %1; Пропущено: %2; Перезаписано: %3")
        .replace("%1", str(int(stats.get("imported", 0))))
        .replace("%2", str(int(stats.get("skipped", 0))))
        .replace("%3", str(int(stats.get("overwritten", 0)))),
    )
