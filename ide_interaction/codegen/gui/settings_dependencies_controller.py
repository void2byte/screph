from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog

import logging
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.manifest import SOURCE_LOCAL
from utils.app_paths import get_runtime_file

from ..editor_host import MonacoLanguageServiceCapability
from ..settings import EditorSettings, get_codegen_settings, save_codegen_settings

logger = logging.getLogger(__name__)


_CODEGEN_DEPENDENCY_COMPONENTS = frozenset(
    {
        "python.automation",
        "script.runtime",
        "codegen.runtime",
    }
)


@dataclass(frozen=True)
class CodegenSettingsDependenciesView:
    project_dir_edit: QLineEdit
    output_dir_edit: QLineEdit
    dependencies_status_label: QLabel
    editor_theme_combo: QComboBox
    editor_font_size_spin: QSpinBox
    editor_tab_size_spin: QSpinBox
    editor_insert_spaces_checkbox: QCheckBox
    editor_word_wrap_combo: QComboBox
    editor_minimap_checkbox: QCheckBox
    editor_render_whitespace_combo: QComboBox
    editor_bracket_colorization_checkbox: QCheckBox
    language_services_status_label: QLabel
    openhands_workspace_mode_combo: QComboBox
    openhands_remote_host_edit: QLineEdit
    openhands_remote_working_dir_edit: QLineEdit
    openhands_remote_api_key_secret_id_edit: QLineEdit
    openhands_remote_timeout_spin: QSpinBox
    openhands_workspace_status_label: QLabel


class CodegenSettingsDependenciesController:
    """Owns Codegen path settings and the shared runtime dependency UI flow."""

    def __init__(
        self,
        *,
        parent: QWidget,
        settings_manager: Any,
        translate: Callable[[str], str],
        apply_editor_settings: Callable[[EditorSettings], None],
        language_service_capabilities: Callable[
            [], Sequence[MonacoLanguageServiceCapability]
        ],
        dependency_service_factory: Callable[[], RuntimeDependencyService]
        | None = None,
    ) -> None:
        self._parent = parent
        self._settings_manager = settings_manager
        self._translate = translate
        self._apply_editor_settings_callback = apply_editor_settings
        self._language_service_capabilities = language_service_capabilities
        self._dependency_service_factory = dependency_service_factory or (
            lambda: RuntimeDependencyService(settings_manager=settings_manager)
        )
        self._view: CodegenSettingsDependenciesView | None = None

    def bind_view(
        self,
        *,
        project_dir_edit: QLineEdit,
        output_dir_edit: QLineEdit,
        dependencies_status_label: QLabel,
        editor_theme_combo: QComboBox,
        editor_font_size_spin: QSpinBox,
        editor_tab_size_spin: QSpinBox,
        editor_insert_spaces_checkbox: QCheckBox,
        editor_word_wrap_combo: QComboBox,
        editor_minimap_checkbox: QCheckBox,
        editor_render_whitespace_combo: QComboBox,
        editor_bracket_colorization_checkbox: QCheckBox,
        language_services_status_label: QLabel,
        openhands_workspace_mode_combo: QComboBox,
        openhands_remote_host_edit: QLineEdit,
        openhands_remote_working_dir_edit: QLineEdit,
        openhands_remote_api_key_secret_id_edit: QLineEdit,
        openhands_remote_timeout_spin: QSpinBox,
        openhands_workspace_status_label: QLabel,
    ) -> None:
        self._view = CodegenSettingsDependenciesView(
            project_dir_edit=project_dir_edit,
            output_dir_edit=output_dir_edit,
            dependencies_status_label=dependencies_status_label,
            editor_theme_combo=editor_theme_combo,
            editor_font_size_spin=editor_font_size_spin,
            editor_tab_size_spin=editor_tab_size_spin,
            editor_insert_spaces_checkbox=editor_insert_spaces_checkbox,
            editor_word_wrap_combo=editor_word_wrap_combo,
            editor_minimap_checkbox=editor_minimap_checkbox,
            editor_render_whitespace_combo=editor_render_whitespace_combo,
            editor_bracket_colorization_checkbox=(
                editor_bracket_colorization_checkbox
            ),
            language_services_status_label=language_services_status_label,
            openhands_workspace_mode_combo=openhands_workspace_mode_combo,
            openhands_remote_host_edit=openhands_remote_host_edit,
            openhands_remote_working_dir_edit=openhands_remote_working_dir_edit,
            openhands_remote_api_key_secret_id_edit=(
                openhands_remote_api_key_secret_id_edit
            ),
            openhands_remote_timeout_spin=openhands_remote_timeout_spin,
            openhands_workspace_status_label=openhands_workspace_status_label,
        )
        self._refresh_language_service_status()

    def load_settings(self) -> None:
        view = self._require_view()
        settings = get_codegen_settings(settings_manager=self._settings_manager)
        settings.load()
        view.project_dir_edit.setText(settings.paths.default_project_dir)
        view.output_dir_edit.setText(settings.paths.default_output_dir)
        self._set_combo_value(view.editor_theme_combo, settings.editor.theme_mode)
        view.editor_font_size_spin.setValue(settings.editor.font_size)
        view.editor_tab_size_spin.setValue(settings.editor.tab_size)
        view.editor_insert_spaces_checkbox.setChecked(
            settings.editor.insert_spaces
        )
        self._set_combo_value(
            view.editor_word_wrap_combo,
            settings.editor.word_wrap,
        )
        view.editor_minimap_checkbox.setChecked(settings.editor.minimap_enabled)
        self._set_combo_value(
            view.editor_render_whitespace_combo,
            settings.editor.render_whitespace,
        )
        view.editor_bracket_colorization_checkbox.setChecked(
            settings.editor.bracket_pair_colorization
        )
        self._set_combo_value(
            view.openhands_workspace_mode_combo,
            settings.openhands.workspace_mode,
        )
        view.openhands_remote_host_edit.setText(
            settings.openhands.remote_host
        )
        view.openhands_remote_working_dir_edit.setText(
            settings.openhands.remote_working_dir
        )
        view.openhands_remote_api_key_secret_id_edit.setText(
            settings.openhands.remote_api_key_secret_id
        )
        view.openhands_remote_timeout_spin.setValue(
            settings.openhands.remote_read_timeout_s
        )
        self._refresh_language_service_status()
        self.refresh_openhands_workspace_status()
        self._apply_editor_settings_callback(settings.editor)

    def apply_editor_settings(self) -> None:
        """Apply persisted settings even when the lazy settings dialog is closed."""

        settings = get_codegen_settings(settings_manager=self._settings_manager)
        settings.load()
        self._apply_editor_settings_callback(settings.editor)

    def save_settings(self) -> None:
        try:
            view = self._require_view()
            settings = get_codegen_settings(settings_manager=self._settings_manager)
            settings.paths.default_project_dir = view.project_dir_edit.text()
            settings.paths.default_output_dir = view.output_dir_edit.text()
            settings.editor.theme_mode = str(
                view.editor_theme_combo.currentData() or ""
            )
            settings.editor.font_size = view.editor_font_size_spin.value()
            settings.editor.tab_size = view.editor_tab_size_spin.value()
            settings.editor.insert_spaces = (
                view.editor_insert_spaces_checkbox.isChecked()
            )
            settings.editor.word_wrap = str(
                view.editor_word_wrap_combo.currentData() or ""
            )
            settings.editor.minimap_enabled = (
                view.editor_minimap_checkbox.isChecked()
            )
            settings.editor.render_whitespace = str(
                view.editor_render_whitespace_combo.currentData() or ""
            )
            settings.editor.bracket_pair_colorization = (
                view.editor_bracket_colorization_checkbox.isChecked()
            )
            settings.openhands.workspace_mode = str(
                view.openhands_workspace_mode_combo.currentData() or ""
            )
            settings.openhands.remote_host = (
                view.openhands_remote_host_edit.text().strip()
            )
            settings.openhands.remote_working_dir = (
                view.openhands_remote_working_dir_edit.text().strip()
            )
            settings.openhands.remote_api_key_secret_id = (
                view.openhands_remote_api_key_secret_id_edit.text().strip()
            )
            settings.openhands.remote_read_timeout_s = (
                view.openhands_remote_timeout_spin.value()
            )
            if save_codegen_settings(settings_manager=self._settings_manager):
                self._apply_editor_settings_callback(settings.editor)
                self.refresh_openhands_workspace_status()
                notifications.information(
                    self._parent,
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Успех')),
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Настройки сохранены')),
                )
                return
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Не удалось сохранить настройки')),
            )
        except Exception as exc:
            logger.exception("Failed to save Codegen settings")
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                str(exc),
            )

    def reset_settings(self) -> None:
        reply = QMessageBox.question(
            self._parent,
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Подтверждение')),
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сбросить все настройки к значениям по умолчанию?')),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            settings = get_codegen_settings(settings_manager=self._settings_manager)
            settings.reset_defaults()
            settings.save()
            self.load_settings()
            notifications.information(
                self._parent,
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Успех')),
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Настройки сброшены')),
            )
        except Exception as exc:
            logger.exception("Failed to reset Codegen settings")
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                str(exc),
            )

    def select_default_project_dir(self) -> None:
        view = self._require_view()
        directory = QFileDialog.getExistingDirectory(
            self._parent,
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Выберите папку с проектами')),
            str(get_runtime_file("automation_runtime", "project")),
        )
        if directory:
            view.project_dir_edit.setText(directory)

    def select_default_output_dir(self) -> None:
        view = self._require_view()
        directory = QFileDialog.getExistingDirectory(
            self._parent,
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Выберите папку вывода')),
        )
        if directory:
            view.output_dir_edit.setText(directory)

    def check_all_dependencies(self) -> None:
        try:
            snapshot = self._dependency_service().refresh_status()
            components = (
                component
                for component in snapshot.components
                if component.id in _CODEGEN_DEPENDENCY_COMPONENTS
            )
            self._set_dependency_status(
                "\n".join(self._format_dependency(component) for component in components)
            )
        except Exception as exc:
            logger.exception("Failed to check Codegen runtime dependencies")
            message = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Ошибка проверки зависимостей: {error}')).format(error=exc)
            self._set_dependency_status(message)
            notifications.warning(
                self._parent,
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Зависимости')),
                message,
            )

    def select_python_runtime(self) -> None:
        self._select_managed_dependency_source(
            component_id="python.automation",
            title=self._translate("Python runtime"),
        )

    def select_automation_runtime(self) -> None:
        self._select_managed_dependency_source(
            component_id="script.runtime",
            title=self._translate("Automation runtime"),
        )

    def open_runtime_dependencies_dialog(self) -> None:
        try:
            from gui.runtime_dependencies_tab import RuntimeDependenciesTab

            dialog = QDialog(self._parent)
            dialog.setWindowTitle(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Зависимости Screph')))
            dialog.setObjectName("codegenRuntimeDependencies")
            dialog.resize(980, 640)
            layout = QVBoxLayout(dialog)
            layout.addWidget(
                RuntimeDependenciesTab(
                    self._settings_manager,
                    parent=dialog,
                ),
                1,
            )
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            show_non_blocking_dialog(
                dialog,
                owner=self._parent,
                on_finished=lambda _result: self.check_all_dependencies(),
            )
        except Exception as exc:
            logger.exception("Failed to open runtime dependency manager")
            notifications.warning(
                self._parent,
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Зависимости')),
                str(exc),
            )

    def _select_managed_dependency_source(
        self,
        *,
        component_id: str,
        title: str,
    ) -> None:
        try:
            service = self._dependency_service()
            service.set_component_enabled(component_id, True)
            service.set_component_source(component_id, SOURCE_LOCAL)
            snapshot = service.refresh_status()
            component = next(
                item for item in snapshot.components if item.id == component_id
            )
            self._set_dependency_status(
                QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "{title}: {dependency_status_text}. Источник выбран: "
                    "{dependency_source_text}. Установка и ремонт выполняются через раздел "
                    "«Компоненты и среды».",
                ).format(
                    title=title,
                    dependency_status_text=self._dependency_status_text(component.status),
                    dependency_source_text=self._dependency_source_text(component.selected_source),
                )
            )
            self.open_runtime_dependencies_dialog()
        except Exception as exc:
            logger.exception("Failed to select managed dependency source")
            notifications.warning(
                self._parent,
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Зависимости')),
                str(exc),
            )

    def _format_dependency(self, component: Any) -> str:
        line = (
            QCoreApplication.translate(
                "CodeIntegrationMessages",
                "{title}: {dependency_status_text}; источник: {dependency_source_text}",
            ).format(
                title=component.title,
                dependency_status_text=self._dependency_status_text(component.status),
                dependency_source_text=self._dependency_source_text(component.selected_source),
            )
        )
        if component.path:
            line += QCoreApplication.translate(
                "CodeIntegrationMessages",
                "; путь: {path}",
            ).format(path=component.path)
        if (
            component.selected_source == "local"
            and component.global_status == "valid"
            and component.estimated_saved_mb_if_global
        ):
            line += (
                QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "; найден global, можно сэкономить {estimated_saved_mb_if_global} MB",
                ).format(estimated_saved_mb_if_global=component.estimated_saved_mb_if_global)
            )
        if component.last_error:
            line += QCoreApplication.translate(
                "CodeIntegrationMessages",
                "; ошибка: {last_error}",
            ).format(last_error=component.last_error)
        return line

    def _require_view(self) -> CodegenSettingsDependenciesView:
        if self._view is None:
            raise RuntimeError("Codegen settings view is not bound.")
        return self._view

    def _dependency_service(self) -> RuntimeDependencyService:
        return self._dependency_service_factory()

    def _set_dependency_status(self, text: str) -> None:
        self._require_view().dependencies_status_label.setText(text)

    def _refresh_language_service_status(self) -> None:
        view = self._require_view()
        embedded_languages: set[str] = set()
        external_languages: set[str] = set()
        external_providers: set[str] = set()
        syntax_only_languages: set[str] = set()
        unavailable_reasons: list[str] = []
        for capability in self._language_service_capabilities():
            if capability.mode == "embedded_worker":
                embedded_languages.update(capability.languages)
            elif capability.mode == "external_lsp":
                external_languages.update(capability.languages)
                if capability.provider:
                    external_providers.add(capability.provider)
            elif capability.mode == "syntax_only":
                syntax_only_languages.update(capability.languages)
            elif capability.mode == "unavailable" and capability.reason:
                unavailable_reasons.append(capability.reason)
        lines = [
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Встроенные language services: {languages}')).format(
                languages=", ".join(sorted(embedded_languages)) or "—"
            ),
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Только подсветка синтаксиса: {languages}')).format(
                languages=", ".join(sorted(syntax_only_languages)) or "—"
            ),
        ]
        if external_languages:
            lines.append(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'External LSP: {languages} · провайдеры: {providers}')).format(
                    languages=", ".join(sorted(external_languages)),
                    providers=", ".join(sorted(external_providers)) or "—",
                )
            )
        if unavailable_reasons:
            lines.append(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Недоступно: {reasons}')).format(
                    reasons="; ".join(unavailable_reasons)
                )
            )
        view.language_services_status_label.setText("\n".join(lines))

    def refresh_openhands_workspace_status(self) -> None:
        """Refresh workspace-mode controls after a user selection or locale change."""

        view = self._view
        if view is None:
            return
        mode = str(view.openhands_workspace_mode_combo.currentData() or "")
        remote_enabled = mode == "remote_shared"
        for control in (
            view.openhands_remote_host_edit,
            view.openhands_remote_working_dir_edit,
            view.openhands_remote_api_key_secret_id_edit,
            view.openhands_remote_timeout_spin,
        ):
            control.setEnabled(remote_enabled)
        if remote_enabled:
            text = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Remote shared: перед каждым conversation выполняется fail-closed проверка agent server, общего mount и импорта Screph tools. Project AGENTS.md/.agents skills передаются на сервер; subagents отключены, пока server не гарантирует modern-only registry. При ошибке локальный fallback не запускается.'))
        else:
            text = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Local workspace: OpenHands выполняется в процессе Screph; опасные full-команды и запуск .agents subagent требуют нативного подтверждения.'))
        view.openhands_workspace_status_label.setText(text)

    @staticmethod
    def _set_combo_value(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index < 0:
            raise ValueError(f"Settings UI does not support value: {value}")
        combo.setCurrentIndex(index)

    def _dependency_status_text(self, status: str) -> str:
        mapping = {
            "valid": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'готово')),
            "missing": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'отсутствует')),
            "broken": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'ошибка')),
            "unknown": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'не проверено')),
            "skipped": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'отключено')),
        }
        return mapping.get(str(status or ""), str(status or ""))

    def _dependency_source_text(self, source: str) -> str:
        mapping = {
            "local": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'локально в ScrephData')),
            "global": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'найдено глобально')),
            "custom": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'свой путь')),
            "install_global": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'глобальная установка')),
            "skip": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'не использовать')),
        }
        return mapping.get(str(source or ""), str(source or ""))


__all__ = [
    "CodegenSettingsDependenciesController",
    "CodegenSettingsDependenciesView",
]
