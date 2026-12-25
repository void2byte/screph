"""Small task-first surface that opens ordinary native CV drafts."""

from __future__ import annotations

from ui_common import notifications

from PySide6.QtCore import QCoreApplication, QEvent, Signal, Slot, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
)

from capability_registry.composition import build_default_capability_registry
from capability_registry.contracts import ProbeClass
from screen_selector.cv.panel.constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    set_current_algo_ui_mode,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.widgets.flow_layout import FlowLayout
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled

from .composition import build_default_task_catalog_service
from .contracts import RecipeKind
from .parameter_widget import RecipeParametersWidget


class CVTaskCatalogWidget(QGroupBox):
    draft_created = Signal()

    def __init__(self, panel, parent=None) -> None:
        super().__init__(self.tr("Готовые задачи"), parent)
        self.setObjectName("CVTaskCatalog")
        self._panel = panel
        self._capabilities_checked = False
        self._parameter_recipe_id = ""
        self._capability_registry = build_default_capability_registry()
        self._service = build_default_task_catalog_service(
            capability_reader=self._capability_registry,
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)
        selection_row = QFormLayout()
        selection_row.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        selection_row.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.task_box = QComboBox(self)
        self.recipe_box = QComboBox(self)
        self.task_box.setObjectName("CVTaskChoice")
        self.recipe_box.setObjectName("CVRecipeChoice")
        for box in (self.task_box, self.recipe_box):
            box.setMinimumContentsLength(12)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.check_button = QPushButton(
            self.tr("Проверить готовность"),
            self,
        )
        self.create_button = QPushButton(
            self.tr("Открыть схему"),
            self,
        )
        self.task_label = QLabel(self.tr("Задача"), self)
        self.task_label.setBuddy(self.task_box)
        self.recipe_label = QLabel(self.tr("Сценарий"), self)
        self.recipe_label.setBuddy(self.recipe_box)
        selection_row.addRow(self.task_label, self.task_box)
        selection_row.addRow(self.recipe_label, self.recipe_box)
        root.addLayout(selection_row)
        action_row = FlowLayout()
        action_row.addWidget(self.check_button)
        action_row.addWidget(self.create_button)
        root.addLayout(action_row)

        catalog_row = FlowLayout()
        self.import_button = QPushButton(
            self.tr("Подключить каталог…"),
            self,
        )
        self.remove_catalog_button = QPushButton(
            self.tr("Удалить пользовательский каталог"),
            self,
        )
        self.remove_catalog_button.setEnabled(False)
        catalog_row.addWidget(self.import_button)
        catalog_row.addWidget(self.remove_catalog_button)
        root.addLayout(catalog_row)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)
        self.parameters_widget = RecipeParametersWidget(self)
        root.addWidget(self.parameters_widget)
        self.restore_button = QPushButton(self.tr("Взять настройки из текущей схемы"), self)
        self.restore_button.setObjectName("CVRecipeRestoreParameters")
        self.restore_button.clicked.connect(self._restore_current_parameters)
        root.addWidget(self.restore_button)
        self.readiness_label = QLabel(self)
        self.readiness_label.setWordWrap(True)
        root.addWidget(self.readiness_label)

        self.task_box.currentIndexChanged.connect(self._task_changed)
        self.recipe_box.currentIndexChanged.connect(self._refresh_details)
        self.check_button.clicked.connect(self._check_readiness)
        self.create_button.clicked.connect(self._create_draft)
        self.import_button.clicked.connect(self._import_user_catalog)
        self.remove_catalog_button.clicked.connect(
            self._remove_user_catalog
        )
        self._populate_tasks()

    def _populate_tasks(self, *, preserve_recipe: bool = False) -> None:
        selected_task_id = str(self.task_box.currentData() or "").strip()
        mode = cv_app_mode_for_panel(self._panel, context="CVTaskCatalogWidget.catalog")
        mode_id = str(getattr(mode, "value", mode) or "")
        tasks = self._service.tasks()
        self.task_box.blockSignals(True)
        # PySide keeps wrappers of items taken through model().item() after a plain clear().
        clear_standard_combo_items(self.task_box)
        for task in sorted(
            (task for task in tasks if mode_id in task.cv_modes),
            key=lambda item: (item.category, item.title),
        ):
            self.task_box.addItem(task.title, task.task_id)
        selected_index = self.task_box.findData(selected_task_id)
        if selected_task_id and selected_index < 0:
            selected = next((task for task in tasks if task.task_id == selected_task_id), None)
            if selected is not None:
                self.task_box.addItem(
                    self.tr("Недоступная задача: {}").format(selected.title), selected_task_id,
                )
                selected_index = self.task_box.count() - 1
                set_combo_item_enabled(self.task_box, selected_index, False)
        if selected_index >= 0:
            self.task_box.setCurrentIndex(selected_index)
        self.task_box.blockSignals(False)
        if preserve_recipe and selected_index >= 0:
            self._refresh_details()
        else:
            self._task_changed()

    def refresh_program_mode_context(self) -> None:
        """Reproject new tasks without replacing the selected recipe/values."""
        self._populate_tasks(preserve_recipe=True)

    @Slot()
    def _task_changed(self) -> None:
        task = self._current_task()
        self.recipe_box.blockSignals(True)
        self.recipe_box.clear()
        if task is not None:
            for recipe in self._service.recipes_for_task(task.task_id):
                self.recipe_box.addItem(recipe.title, recipe.recipe_id)
            default_index = self.recipe_box.findData(task.default_recipe_id)
            if default_index >= 0:
                self.recipe_box.setCurrentIndex(default_index)
        self.recipe_box.blockSignals(False)
        self._refresh_details()

    @Slot()
    def _refresh_details(self) -> None:
        task = self._current_task()
        recipe_id = self._current_recipe_id()
        if task is None or not recipe_id:
            self.summary_label.clear()
            self.readiness_label.clear()
            self.create_button.setEnabled(False)
            self.remove_catalog_button.setEnabled(False)
            return
        readiness = self._service.readiness(task.task_id, recipe_id)
        output_names = {
            "cv.output.text_regions": self.tr("области текста и распознанный текст"),
            "cv.output.mask_contours": self.tr("маска и контуры областей"),
            "cv.output.contours": self.tr("контуры"),
            "cv.output.components": self.tr("маска и число связанных областей"),
            "cv.output.shape_layout": self.tr("формы и расположение областей"),
            "cv.output.ui_elements": self.tr("кандидаты элементов интерфейса"),
        }
        self.summary_label.setText(
            self.tr("{summary} Результат: {output}.").format(
                summary=self.tr(task.summary),
                output=output_names.get(task.output_contract_id, self.tr("по описанию каталога")),
            )
        )
        state_names = {
            "ready": self.tr("готово"), "needs_setup": self.tr("требуется настройка"),
            "blocked": self.tr("запуск заблокирован"), "degraded": self.tr("есть ограничения"),
            "unavailable": self.tr("недоступно"), "unknown": self.tr("не проверено"),
            "checking": self.tr("идёт проверка"), "error": self.tr("ошибка проверки"),
        }
        details = self.tr("Готовность: {state}").format(
            state=state_names[readiness.state.value],
        )
        reasons = (*readiness.blocker_codes, *readiness.warning_codes)
        self.readiness_label.setToolTip("\n".join((*reasons, *self._service.catalog_warnings)))
        if self._service.catalog_warnings:
            details += self.tr("; часть подключённых каталогов не удалось загрузить")
        if not self._capabilities_checked:
            details += self.tr(
                "; проверка окружения ещё не запускалась"
            )
        self.readiness_label.setText(details)
        mode = cv_app_mode_for_panel(
            self._panel,
            context="CVTaskCatalogWidget",
        )
        recipe = self._service.registry.recipe(recipe_id)
        if self._parameter_recipe_id != recipe_id:
            self.parameters_widget.set_parameters(recipe.parameters)
            self._parameter_recipe_id = recipe_id
        self.restore_button.setVisible(bool(recipe.parameters))
        editor = getattr(self._panel, "pipeline_editor", None)
        editor_supports_recipe = (
            editor is not None
            and (
                recipe.kind is RecipeKind.LINEAR_PIPELINE
                or (
                    recipe.kind is RecipeKind.METHOD_GRAPH
                    and callable(getattr(editor, "apply_graph_spec_transition", None))
                )
            )
        )
        self.create_button.setEnabled(
            readiness.can_open_draft
            and mode is not None
            and mode.value in task.cv_modes
            and mode.value in recipe.cv_modes
            and editor_supports_recipe
        )
        self.remove_catalog_button.setEnabled(
            bool(
                self._service.user_catalog_digest_for_task(
                    task.task_id
                )
            )
        )
        if mode is None or mode.value not in task.cv_modes or mode.value not in recipe.cv_modes:
            self.readiness_label.setText(
                self.readiness_label.text()
                + self.tr("; рецепт недоступен для новой задачи в текущем режиме; выбор и параметры сохранены")
            )

    @Slot()
    def _check_readiness(self) -> None:
        self.check_button.setEnabled(False)
        try:
            self._capability_registry.refresh_passive(max_workers=3)
            self._capability_registry.refresh_probe_class(
                ProbeClass.PASSIVE_IO,
                max_workers=2,
            )
            self._capabilities_checked = True
            self._refresh_details()
        except Exception as exc:
            self.readiness_label.setText(
                self.tr("Проверка готовности не выполнена: {}").format(
                    type(exc).__name__
                )
            )
        finally:
            self.check_button.setEnabled(True)

    @Slot()
    def _import_user_catalog(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Подключить каталог задач"),
            "",
            self.tr("JSON (*.json)"),
        )
        if not path:
            return
        try:
            installed = self._service.install_user_catalog(path)
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("Каталог задач"),
                self.tr("Каталог отклонён: {}").format(
                    str(exc) or type(exc).__name__
                ),
            )
            return
        self._populate_tasks()
        if installed.task_ids:
            imported_index = self.task_box.findData(installed.task_ids[0])
            if imported_index >= 0:
                self.task_box.setCurrentIndex(imported_index)
        self.readiness_label.setText(
            self.tr(
                "Пользовательский каталог подключён: "
                "задач — {tasks}, рецептов — {recipes}."
            ).format(
                tasks=len(installed.task_ids),
                recipes=len(installed.recipe_ids),
            )
        )

    @Slot()
    def _remove_user_catalog(self) -> None:
        task = self._current_task()
        if task is None:
            return
        digest = self._service.user_catalog_digest_for_task(task.task_id)
        if not digest:
            return
        answer = QMessageBox.question(
            self,
            self.tr("Удалить пользовательский каталог?"),
            self.tr(
                "Будет удалён весь подключённый каталог, "
                "содержащий выбранную задачу. Продолжить?"
            ),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = self._service.remove_user_catalog(digest)
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("Каталог задач"),
                self.tr("Не удалось удалить каталог: {}").format(
                    str(exc) or type(exc).__name__
                ),
            )
            return
        self._populate_tasks()
        if removed:
            self.readiness_label.setText(
                self.tr("Пользовательский каталог удалён.")
            )

    @Slot()
    def _create_draft(self) -> None:
        from screen_selector.program_mode_runtime import program_mode_projection_error
        projection_error = program_mode_projection_error(self._panel)
        if projection_error:
            notifications.information(
                self, self.tr("CV-рецепт"),
                self.tr("Создание заблокировано: режим программы не восстановлен. {reason}").format(reason=projection_error),
            )
            return
        task = self._current_task()
        recipe_id = self._current_recipe_id()
        editor = getattr(self._panel, "pipeline_editor", None)
        if task is None or not recipe_id or editor is None:
            return
        mode = cv_app_mode_for_panel(
            self._panel,
            context="CVTaskCatalogWidget.create_draft",
        )
        recipe = self._service.registry.recipe(recipe_id)
        if mode is None or mode.value not in task.cv_modes or mode.value not in recipe.cv_modes:
            notifications.information(
                self,
                self.tr("CV-рецепт"),
                self.tr(
                    "Рецепт недоступен для новой задачи в текущем режиме. "
                    "Выберите совместимую задачу или вернитесь к исходному режиму."
                ),
            )
            return
        try:
            values = self.parameters_widget.values()
            compiled = self._service.compile_native_plan(
                task.task_id,
                recipe_id=recipe_id,
                cv_mode=mode.value,
                parameter_values=values,
            )
            if not compiled.compatible:
                raise ValueError(
                    getattr(compiled, "issue_message", "")
                    or getattr(compiled, "issue_code", "")
                    or "; ".join(getattr(compiled, "issues", ()) or ())
                    or "pipeline_incompatible"
                )
            draft = self._service.create_native_draft(
                task.task_id,
                recipe_id=recipe_id,
                cv_mode=mode.value,
                parameter_values=values,
            )
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("CV-рецепт"),
                self.tr("Не удалось создать черновик: {}").format(
                    str(exc) or type(exc).__name__
                ),
            )
            return

        if recipe.kind is RecipeKind.METHOD_GRAPH:
            current = editor.get_graph_spec()
            current_generation = editor.get_graph_authority_generation()
            has_authored_content = any(
                str(getattr(node, "node_type", "") or "")
                not in {
                    "source_image",
                    "source_frame_stream",
                    "result_output",
                    "preview_output",
                }
                for node in tuple(getattr(current, "nodes", ()) or ())
            )
            replace_title = self.tr("Заменить черновик графа?")
            replace_message = self.tr(
                "Текущий граф обработки будет заменён рецептом "
                "«{}». Продолжить?"
            ).format(self.recipe_box.currentText())
        else:
            current = editor.get_spec()
            has_authored_content = bool(
                tuple(getattr(current, "steps", ()) or ())
            )
            replace_title = self.tr("Заменить черновик цепочки?")
            replace_message = self.tr(
                "Текущая цепочка обработки будет заменена рецептом "
                "«{}». Продолжить?"
            ).format(self.recipe_box.currentText())
        if has_authored_content:
            answer = QMessageBox.question(
                self,
                replace_title,
                replace_message,
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        try:
            if recipe.kind is RecipeKind.METHOD_GRAPH:
                from screen_selector.cv.pipeline.method_graph_ui.models import graph_spec_semantic_digest

                editor.apply_graph_spec_transition(
                    draft,
                    expected_spec_id=current.spec_id,
                    expected_revision=current.revision,
                    expected_semantic_digest=graph_spec_semantic_digest(current),
                    expected_authority_generation=current_generation,
                    mutation_identity_policy="replace",
                    mutation_origin="task_catalog",
                    mutation_operation="create_catalog_graph_draft",
                    mutation_message=self.tr("Открыть готовый сценарий"),
                )
                runtime_mode = UI_MODE_PIPELINE_GRAPH
            else:
                editor.import_spec(
                    draft,
                    silent=False,
                    mutation_origin="task_catalog",
                    mutation_operation="create_catalog_pipeline_draft",
                )
                runtime_mode = UI_MODE_PIPELINE_LINEAR
        except Exception as exc:
            notifications.critical(
                self, self.tr("CV-рецепт"),
                self.tr("Не удалось открыть схему: {}").format(str(exc) or type(exc).__name__),
            )
            return
        if hasattr(editor, "select_runtime_mode"):
            editor.select_runtime_mode(runtime_mode)
        set_current_algo_ui_mode(
            self._panel,
            runtime_mode,
            emit_signal=True,
        )
        self.readiness_label.setText(
            self.tr(
                "Черновик создан: {task} → {recipe}. "
                "Проверьте параметры перед запуском."
            ).format(
                task=task.title,
                recipe=self.recipe_box.currentText(),
            )
        )
        self.draft_created.emit()

    def _restore_current_parameters(self) -> None:
        editor = getattr(self._panel, "pipeline_editor", None)
        recipe = self._service.registry.recipe(self._current_recipe_id())
        if editor is None:
            return
        draft = editor.get_graph_spec() if recipe.kind is RecipeKind.METHOD_GRAPH else editor.get_spec()
        metadata = dict(getattr(draft, "metadata", {}) or {}).get("task_catalog", {})
        try:
            if metadata.get("recipe_id") != recipe.recipe_id:
                raise ValueError("recipe_mismatch")
            values = self._service.parameters_for_draft(draft)
        except (KeyError, TypeError, ValueError):
            self.readiness_label.setText(self.tr(
                "Текущая схема изменена вручную или создана другим рецептом. "
                "Общие настройки не восстановлены; изменения схемы сохранены."
            ))
            return
        self.parameters_widget.set_values(values)
        self.readiness_label.setText(self.tr("Общие настройки восстановлены из текущей схемы."))

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Готовые задачи"))
        if self.window().objectName() == "CVTaskCatalogDialog":
            self.window().setWindowTitle(self.tr("Готовые задачи"))
        self.task_label.setText(self.tr("Задача"))
        self.recipe_label.setText(self.tr("Сценарий"))
        self.check_button.setText(self.tr("Проверить готовность"))
        self.create_button.setText(self.tr("Открыть схему"))
        self.import_button.setText(self.tr("Подключить каталог…"))
        self.remove_catalog_button.setText(self.tr("Удалить пользовательский каталог"))
        self.restore_button.setText(self.tr("Взять настройки из текущей схемы"))
        self._refresh_details()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "restore_button"):
            self.retranslate_ui()

    def _current_task(self):
        task_id = str(self.task_box.currentData() or "").strip()
        if not task_id:
            return None
        return self._service.registry.task(task_id)

    def _current_recipe_id(self) -> str:
        return str(self.recipe_box.currentData() or "").strip()


def install_task_catalog_surface(panel):
    editor = getattr(panel, "pipeline_editor", None)
    if editor is None:
        return None
    existing = getattr(panel, "task_catalog_widget", None)
    if existing is not None:
        return existing
    host = editor.parentWidget()
    layout = host.layout() if host is not None else None
    if layout is None:
        return None
    widget = CVTaskCatalogWidget(panel, host)
    index = layout.indexOf(editor)
    if index < 0:
        layout.addWidget(widget)
    else:
        layout.insertWidget(index, widget)
    panel.task_catalog_widget = widget
    return widget


def open_task_catalog_dialog(panel, parent=None):
    """Load the preview only on explicit request, without changing startup flags."""
    dialog = QDialog(parent or panel)
    dialog.setObjectName("CVTaskCatalogDialog")
    dialog.setWindowTitle(QCoreApplication.translate("CVTaskCatalogWidget", "Готовые задачи"))
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    layout = QVBoxLayout(dialog)
    scroll = QScrollArea(dialog)
    scroll.setWidgetResizable(True)
    widget = CVTaskCatalogWidget(panel, scroll)
    widget.draft_created.connect(dialog.accept)
    scroll.setWidget(widget)
    layout.addWidget(scroll)
    dialog.resize(780, 660)
    dialog.open()
    return dialog


__all__ = ["CVTaskCatalogWidget", "install_task_catalog_surface", "open_task_catalog_dialog"]
