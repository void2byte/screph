"""Live Selector endpoint and UI entry for Code ↔ Canvas navigation."""

from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ide_interaction.codegen.navigation.contracts import (
    NavigationOutcome,
    ObjectCatalog,
    ObjectNode,
    ObjectRef,
)
from screen_selector.selector.application.code_navigation_catalog import (
    CatalogBuilder,
    add_learning_nodes,
    add_selector_objects,
    load_dataset_version_manifest,
    load_project_catalog,
)
from screen_selector.selector.application.code_navigation_projection import (
    dataset_key_value,
    is_dataset_area_value,
    object_properties,
    object_value,
)
from screen_selector.selector.persistence.project_location import (
    resolve_code_project_location,
    resolve_project_location,
)

logger = logging.getLogger(__name__)



class _DatasetVersionDialog(QDialog):
    """Exact read-only owner card; it never opens or mutates the draft dataset."""

    def __init__(self, manifest: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._manifest = dict(manifest)
        self.setObjectName("selectorDatasetVersionCard")
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        self.heading = QLabel(self)
        self.heading.setObjectName("selectorDatasetVersionHeading")
        self.heading.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.heading)
        self.summary = QLabel(self)
        self.summary.setObjectName("selectorDatasetVersionSummary")
        self.summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary)
        self.manifest_view = QPlainTextEdit(self)
        self.manifest_view.setObjectName("selectorDatasetVersionManifest")
        self.manifest_view.setReadOnly(True)
        self.manifest_view.setPlainText(
            json.dumps(self._manifest, ensure_ascii=False, indent=2, sort_keys=True)
        )
        layout.addWidget(self.manifest_view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        version_id = str(self._manifest.get("version_id") or "")
        self.setWindowTitle(
            QCoreApplication.translate('SelectorCodeNavigation', "Версия датасета: {version_id}").format(version_id=version_id)
        )
        self.heading.setText(
            QCoreApplication.translate('SelectorCodeNavigation', "Замороженная версия {version_id}").format(version_id=version_id)
        )
        self.summary.setText(
            QCoreApplication.translate('SelectorCodeNavigation', "Датасет: {dataset_id}\nЗадача: {task_ref}\nСоздана: {created_at}").format(
                dataset_id=str(self._manifest.get("dataset_id") or "—"),
                task_ref=str(self._manifest.get("task_ref") or "—"),
                created_at=str(self._manifest.get("created_at") or "—"),
            )
        )

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class SelectorNavigationAdapter:
    """Validate identities and reveal current objects through their owners."""

    def __init__(self, main_window) -> None:
        self.main_window = main_window
        main_window.code_navigation_adapter = self

    def current_project_path(self) -> Path | None:
        canvas = getattr(self.main_window, "canvas_controller", None)
        raw = str(getattr(canvas, "current_project_file_path", "") or "").strip()
        if not raw:
            return None
        try:
            return resolve_project_location(raw).canonical_path
        except (OSError, ValueError):
            return None

    def current_project_id(self) -> str:
        canvas = getattr(self.main_window, "canvas_controller", None)
        manager = getattr(canvas, "data_manager", None)
        return str(getattr(manager, "current_project_id", "") or "").strip()

    def catalog(self) -> ObjectCatalog:
        path = self.current_project_path()
        project_id = self.current_project_id()
        if path is None:
            if not project_id:
                raise RuntimeError("Selector has no current project identity")
            return ObjectCatalog(
                project_id,
                (),
                issues=("Save the Selector project to enable Code navigation.",),
            )
        catalog = load_project_catalog(path)
        if project_id and catalog.project_id != project_id:
            raise RuntimeError("Loaded Selector project identity is stale")
        builder = CatalogBuilder(catalog.project_id)
        for node in catalog.nodes:
            if node.ref.kind not in {"element", "feature", "edge", "dataset"}:
                builder.add(node)
        for issue in catalog.issues:
            builder.issue(issue)
        canvas = getattr(self.main_window, "canvas_controller", None)
        add_selector_objects(
            builder,
            getattr(canvas, "elements_map", {}).values(),
            getattr(canvas, "features_map", {}).values(),
            getattr(canvas, "edges_map", {}).values(),
        )
        learning = getattr(self.main_window, "learning_workspace", None)
        scope = getattr(learning, "scope_root", None)
        if isinstance(scope, Path) and scope.is_dir():
            add_learning_nodes(builder, catalog.project_id, scope_root=scope)
        self._add_live_presentations(builder)
        return builder.catalog(revision=catalog.revision)

    def _add_live_presentations(self, builder: CatalogBuilder) -> None:
        controller = getattr(self.main_window, "canvas_presentation_controller", None)
        specs = tuple(controller.specs()) if controller is not None else ()
        for spec in specs:
            presentation_id = str(getattr(spec, "presentation_id", "") or "")
            if not presentation_id:
                continue
            run_id = str(getattr(spec, "run_ref", "") or "").removeprefix("run:")
            parent = next(
                (
                    node
                    for node in builder.nodes.values()
                    if node.ref.kind == "cv_run" and node.ref.object_id == run_id
                ),
                None,
            )
            ref = builder.ref("presentation", presentation_id, spec.descriptor_hash)
            presentation = builder.add(
                ObjectNode(
                    ref,
                    str(getattr(spec, "label", "") or presentation_id),
                    parent.key if parent else "",
                    aliases=(f"presentation:{presentation_id}",),
                    detail=str(getattr(getattr(spec, "kind", None), "value", "") or ""),
                    related_keys=((parent.key,) if parent else ()),
                )
            )
            if parent is not None:
                builder.nodes[parent.key] = replace(
                    parent,
                    can_reveal=True,
                    related_keys=tuple(
                        dict.fromkeys((*parent.related_keys, presentation.key))
                    ),
                )
        revealable_runs = {
            node.ref.object_id
            for node in builder.nodes.values()
            if node.ref.kind == "cv_run" and node.can_reveal
        }
        for key, node in tuple(builder.nodes.items()):
            if node.ref.kind != "cv_output":
                continue
            try:
                run_id, output_key = json.loads(node.ref.object_id)
            except (TypeError, ValueError):
                continue
            if run_id in revealable_runs and self._presentation_for_output(
                str(run_id), str(output_key), artifact_ref=node.detail
            ) is not None:
                builder.nodes[key] = replace(node, can_reveal=True)

    def ref_for_subject(self, kind: str, object_id: object) -> ObjectRef | None:
        normalized_kind = str(kind or "").strip()
        identity = str(object_id or "").strip()
        if not identity:
            return None
        if normalized_kind == "element":
            element = self._element_by_numeric_id(identity)
            identity = str(getattr(element, "uuid_val", "") or "")
        if normalized_kind not in {"element", "feature", "edge", "dataset"}:
            return None
        project_id = self.current_project_id()
        return (
            ObjectRef(project_id, normalized_kind, identity)
            if project_id and identity
            else None
        )

    def reveal(self, object_ref: ObjectRef) -> NavigationOutcome:
        if not isinstance(object_ref, ObjectRef):
            return NavigationOutcome("invalid", QCoreApplication.translate('SelectorCodeNavigation', "Получена некорректная ссылка на объект."))
        project_id = self.current_project_id()
        if not project_id or object_ref.project_id != project_id:
            return NavigationOutcome(
                "project_mismatch",
                QCoreApplication.translate('SelectorCodeNavigation', "Запрошенный объект относится к другому проекту Selector."),
            )
        blocked = self._gesture_blocker()
        if blocked:
            return NavigationOutcome("blocked", blocked)
        try:
            if object_ref.kind == "element":
                return self._reveal_element(object_ref)
            if object_ref.kind == "feature":
                return self._reveal_feature(object_ref)
            if object_ref.kind == "edge":
                return self._reveal_edge(object_ref)
            if object_ref.kind == "dataset":
                return self._reveal_dataset(object_ref.object_id)
            if object_ref.kind in {"dataset_version", "model"}:
                return self._reveal_learning(object_ref)
            if object_ref.kind == "presentation":
                return self._reveal_presentation(object_ref)
            if object_ref.kind == "cv_run":
                spec = self._presentation_for_run(object_ref.object_id)
                return (
                    self._assign_presentation(spec)
                    if spec is not None
                    else NavigationOutcome(
                        "unsupported",
                        QCoreApplication.translate('SelectorCodeNavigation', "Для этого сохранённого запуска CV нет точного представления на Canvas."),
                    )
                )
            if object_ref.kind == "cv_output":
                return self._reveal_cv_output(object_ref)
            if object_ref.kind == "operation":
                from .code_navigation_sources import reveal_owned_source
                return reveal_owned_source(self, object_ref)
        except Exception as error:
            logger.exception("Selector code navigation reveal failed")
            return NavigationOutcome("error", str(error) or type(error).__name__)
        return NavigationOutcome("unsupported", QCoreApplication.translate('SelectorCodeNavigation', "Этот объект нельзя показать в Selector."))

    def _gesture_blocker(self) -> str:
        canvas = getattr(self.main_window, "canvas_controller", None)
        session = getattr(canvas, "interaction_session", None)
        pending = getattr(session, "gesture_pending", None)
        if callable(pending) and pending():
            return QCoreApplication.translate('SelectorCodeNavigation', "Завершите активный жест на Canvas перед переходом.")
        input_binding = getattr(canvas, "input_binding", None)
        if bool(getattr(input_binding, "gesture_active", False)):
            return QCoreApplication.translate('SelectorCodeNavigation', "Завершите активный жест на Canvas перед переходом.")
        if getattr(canvas, "_object_marquee_session", None) is not None:
            return QCoreApplication.translate('SelectorCodeNavigation', "Завершите активное выделение на Canvas перед переходом.")
        geometry = getattr(canvas, "_geometry_edit_manager", None)
        if getattr(geometry, "session", None) is not None:
            return QCoreApplication.translate('SelectorCodeNavigation', "Завершите редактирование геометрии перед переходом.")
        return ""

    def _element_by_numeric_id(self, numeric_id: str):
        manager = getattr(self.main_window, "selection_manager", None)
        getter = getattr(manager, "get_element_by_id", None)
        return getter(str(numeric_id)) if callable(getter) else None

    def _element_by_uuid(self, uuid_value: str):
        manager = getattr(self.main_window, "selection_manager", None)
        getter = getattr(manager, "get_element_by_uuid", None)
        if callable(getter):
            return getter(str(uuid_value))
        canvas = getattr(self.main_window, "canvas_controller", None)
        return next(
            (
                item
                for item in getattr(canvas, "elements_map", {}).values()
                if str(getattr(item, "uuid_val", "") or "") == uuid_value
            ),
            None,
        )

    def _reveal_element(self, object_ref: ObjectRef) -> NavigationOutcome:
        element = self._element_by_uuid(object_ref.object_id)
        if element is None:
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Элемент Selector удалён или относится к истории."))
        source_outcome = self._ensure_object_source(element)
        if source_outcome is not None:
            return source_outcome
        numeric_id = str(getattr(element, "id", "") or "")
        canvas = getattr(self.main_window, "canvas_controller", None)
        canvas.update_view_for_selection(numeric_id)
        if hasattr(canvas, "selection_subject"):
            subject = getattr(canvas, "selection_subject", None)
            if str(getattr(subject, "id", "") or "") != numeric_id:
                return NavigationOutcome(
                    "unavailable",
                    QCoreApplication.translate('SelectorCodeNavigation', "Элемент существует, но сейчас не может быть показан на Canvas."),
                )
        panel = getattr(self.main_window, "info_panel_controller", None)
        if panel is not None:
            panel.update_for_new_selection(numeric_id)
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Элемент показан в Selector."))

    def _reveal_feature(self, object_ref: ObjectRef) -> NavigationOutcome:
        canvas = getattr(self.main_window, "canvas_controller", None)
        feature = getattr(canvas, "features_map", {}).get(object_ref.object_id)
        if feature is None:
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Признак Selector удалён или относится к истории."))
        source_outcome = self._ensure_object_source(feature)
        if source_outcome is not None:
            return source_outcome
        canvas.select_feature_on_canvas(object_ref.object_id)
        panel = getattr(self.main_window, "info_panel_controller", None)
        if panel is not None:
            panel.update_for_new_feature_selection(object_ref.object_id)
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Признак показан в Selector."))

    def _reveal_edge(self, object_ref: ObjectRef) -> NavigationOutcome:
        canvas = getattr(self.main_window, "canvas_controller", None)
        if object_ref.object_id not in getattr(canvas, "edges_map", {}):
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Связь Selector удалена или относится к истории."))
        panel = getattr(self.main_window, "info_panel_controller", None)
        if panel is None:
            return NavigationOutcome("unavailable", QCoreApplication.translate('SelectorCodeNavigation', "Инспектор Selector недоступен."))
        panel.update_for_new_edge_selection(object_ref.object_id)
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Связь показана в Selector."))

    def _reveal_dataset(self, dataset_id: str) -> NavigationOutcome:
        canvas = getattr(self.main_window, "canvas_controller", None)
        found = False
        for element in getattr(canvas, "elements_map", {}).values():
            try:
                if is_dataset_area_value(element) and dataset_key_value(element) == dataset_id:
                    found = True
                    break
            except (TypeError, ValueError):
                continue
        learning = getattr(self.main_window, "learning_workspace", None)
        if not found and learning is not None:
            found = any(
                str(getattr(item, "draft_id", "") or "") == dataset_id
                for item in getattr(learning, "_dataset_choices", ())
            )
        if not found:
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Датасет Learning недоступен в этом проекте."))
        panel = getattr(self.main_window, "info_panel_widget", None)
        if panel is None:
            return NavigationOutcome("unavailable", QCoreApplication.translate('SelectorCodeNavigation', "Инспектор датасета Selector недоступен."))
        panel.show_dataset_reference(dataset_id)
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Датасет показан в инспекторе Selector."))

    def _reveal_learning(self, object_ref: ObjectRef) -> NavigationOutcome:
        catalog = self.catalog()
        node = next((item for item in catalog.nodes if item.key == object_ref.key), None)
        if node is None:
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Объект Learning недоступен или относится к истории."))
        if object_ref.kind == "dataset_version":
            learning = getattr(self.main_window, "learning_workspace", None)
            scope = getattr(learning, "scope_root", None)
            try:
                manifest = load_dataset_version_manifest(
                    object_ref.project_id,
                    object_ref,
                    scope_root=scope if isinstance(scope, Path) else None,
                )
            except FileNotFoundError:
                return NavigationOutcome(
                    "not_found", QCoreApplication.translate('SelectorCodeNavigation', "Точная версия датасета больше недоступна.")
                )
            except ValueError:
                return NavigationOutcome(
                    "stale",
                    QCoreApplication.translate('SelectorCodeNavigation', "Версия или контрольная сумма датасета изменилась."),
                )
            return self._show_dataset_version(manifest)
        learning = getattr(self.main_window, "learning_workspace", None)
        if learning is None:
            return NavigationOutcome("unavailable", QCoreApplication.translate('SelectorCodeNavigation', "Инспектор Learning недоступен."))
        learning.activate(open_canvas_sample=False)
        learning._refresh_promoted_models(preferred_model_id=object_ref.object_id)
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Опубликованная модель показана в Learning."))

    def _show_dataset_version(self, manifest: dict) -> NavigationOutcome:
        parent = self.main_window if isinstance(self.main_window, QWidget) else None
        dialog = _DatasetVersionDialog(manifest, parent)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialogs = getattr(self.main_window, "_dataset_version_navigation_dialogs", None)
        if not isinstance(dialogs, list):
            dialogs = []
            setattr(self.main_window, "_dataset_version_navigation_dialogs", dialogs)
        dialogs.append(dialog)
        dialog.destroyed.connect(
            lambda *_args, item=dialog, owned=dialogs: (
                owned.remove(item) if item in owned else None
            )
        )
        outcome = self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Точная версия датасета открыта для чтения."))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return outcome

    def _ensure_object_source(self, value: object) -> NavigationOutcome | None:
        if self._source_is_current(value):
            return None
        properties = object_properties(value)
        source_ref = str(properties.get("geometry_source_ref") or "").strip()
        source_digest = str(
            properties.get("geometry_source_sha256")
            or properties.get("geometry_source_revision")
            or ""
        ).strip()
        if not source_ref or not source_digest:
            return NavigationOutcome(
                "stale",
                QCoreApplication.translate('SelectorCodeNavigation', "Источник или кадр объекта нельзя восстановить однозначно."),
            )
        source_path = Path(source_ref)
        if not source_path.is_absolute():
            project_path = self.current_project_path()
            if project_path is None:
                return NavigationOutcome(
                    "stale", QCoreApplication.translate('SelectorCodeNavigation', "Сохранённый источник объекта недоступен.")
                )
            source_path = project_path.parent / source_path
        if not source_path.is_file():
            return NavigationOutcome(
                "stale", QCoreApplication.translate('SelectorCodeNavigation', "Сохранённый источник объекта недоступен.")
            )
        from screen_selector.selector.ui.canvas.adapters.source_navigation import (
            open_object_source,
        )

        canvas = getattr(self.main_window, "canvas_controller", None)
        if canvas is None or not open_object_source(canvas, value):
            return NavigationOutcome(
                "stale", QCoreApplication.translate('SelectorCodeNavigation', "Не удалось открыть точный источник объекта.")
            )
        if not self._source_is_current(value):
            return NavigationOutcome(
                "stale", QCoreApplication.translate('SelectorCodeNavigation', "Открытый источник не совпадает с источником объекта.")
            )
        return None

    def _revealed(self, message: str) -> NavigationOutcome:
        is_minimized = getattr(self.main_window, "isMinimized", None)
        if callable(is_minimized) and is_minimized():
            normal = getattr(self.main_window, "showNormal", None)
            if callable(normal):
                normal()
        else:
            show = getattr(self.main_window, "show", None)
            if callable(show):
                show()
        raiser = getattr(self.main_window, "raise_", None)
        if callable(raiser):
            raiser()
        activate = getattr(self.main_window, "activateWindow", None)
        if callable(activate):
            activate()
        return NavigationOutcome("revealed", message)

    def _source_is_current(self, value: object) -> bool:
        canvas = getattr(self.main_window, "canvas_controller", None)
        owner_id = str(object_value(value, "owner_element_id", "") or "")
        token = canvas.build_selection_context_token(owner_id or None)
        geometry = object_value(value, "geometry", None)
        expected_revision = str(
            object_value(geometry, "source_revision", "")
            or object_properties(value).get("geometry_source_sha256")
            or object_properties(value).get("geometry_source_revision")
            or ""
        ).strip().removeprefix("sha256:")
        current_revision = str(
            canvas.geometry_source_revision_token() or ""
        ).strip().removeprefix("sha256:")
        if expected_revision and current_revision and expected_revision != current_revision:
            return False
        source = object_value(value, "source", {})
        if not isinstance(source, dict):
            source = {}
        expected_source = str(source.get("source_ref") or "").strip()
        expected_frame = str(
            source.get("frame_ref")
            or object_properties(value).get("geometry_source_frame_ref")
            or ""
        ).strip()
        return not (
            (expected_source and expected_source != str(token.source_ref or ""))
            or (expected_frame and expected_frame != str(token.frame_ref or ""))
        )

    def _presentation_for_run(self, run_id: str):
        controller = getattr(self.main_window, "canvas_presentation_controller", None)
        candidates = [
            spec
            for spec in (tuple(controller.specs()) if controller is not None else ())
            if str(getattr(spec, "run_ref", "") or "").removeprefix("run:")
            == str(run_id)
        ]
        return sorted(candidates, key=lambda item: item.presentation_id)[0] if candidates else None

    def _presentation_for_output(
        self,
        run_id: str,
        output_key: str,
        *,
        artifact_ref: str = "",
    ):
        controller = getattr(self.main_window, "canvas_presentation_controller", None)
        matches = []
        for spec in tuple(controller.specs()) if controller is not None else ():
            if str(getattr(spec, "run_ref", "") or "").removeprefix("run:") != run_id:
                continue
            provenance = dict(getattr(spec, "provenance", {}) or {})
            processing = dict(getattr(spec, "processing", {}) or {})
            explicit_keys = {
                str(provenance.get("output_key") or ""),
                str(processing.get("output_key") or ""),
            }
            durable_ref = str(
                provenance.get("durable_artifact_ref")
                or getattr(spec, "artifact_ref", "")
                or ""
            ).strip()
            key_match = output_key in explicit_keys
            artifact_match = bool(artifact_ref and durable_ref == artifact_ref)
            if key_match and artifact_ref and durable_ref and not artifact_match:
                continue
            if key_match or artifact_match:
                matches.append(spec)
        return matches[0] if len(matches) == 1 else None

    def _reveal_cv_output(self, object_ref: ObjectRef) -> NavigationOutcome:
        try:
            run_id, output_key = json.loads(object_ref.object_id)
        except (TypeError, ValueError):
            return NavigationOutcome("invalid", QCoreApplication.translate('SelectorCodeNavigation', "Идентификатор результата CV некорректен."))
        if not isinstance(run_id, str) or not isinstance(output_key, str):
            return NavigationOutcome("invalid", QCoreApplication.translate('SelectorCodeNavigation', "Идентификатор результата CV некорректен."))
        node = next(
            (
                node
                for node in self.catalog().nodes
                if node.ref == object_ref and node.ref.kind == "cv_output"
            ),
            None,
        )
        if node is None:
            return NavigationOutcome(
                "not_found",
                QCoreApplication.translate('SelectorCodeNavigation', "Сохранённый результат CV больше недоступен."),
            )
        spec = self._presentation_for_output(
            run_id,
            output_key,
            artifact_ref=node.detail,
        )
        if spec is None:
            return NavigationOutcome(
                "unsupported",
                QCoreApplication.translate('SelectorCodeNavigation', "Для этого результата CV нет точного представления на Canvas."),
            )
        return self._assign_presentation(spec)

    def _reveal_presentation(self, object_ref: ObjectRef) -> NavigationOutcome:
        controller = getattr(self.main_window, "canvas_presentation_controller", None)
        spec = controller.spec(object_ref.object_id) if controller is not None else None
        if spec is None:
            return NavigationOutcome("not_found", QCoreApplication.translate('SelectorCodeNavigation', "Представление Canvas больше недоступно."))
        if object_ref.revision and object_ref.revision != spec.descriptor_hash:
            return NavigationOutcome("stale", QCoreApplication.translate('SelectorCodeNavigation', "Версия представления Canvas изменилась."))
        return self._assign_presentation(spec)

    def _assign_presentation(self, spec) -> NavigationOutcome:
        canvas = getattr(self.main_window, "canvas_controller", None)
        source_ref = str(getattr(spec, "canonical_source_ref", "") or "")
        current_source = str(getattr(getattr(canvas, "image_source", None), "source_ref", "") or "")
        frame_ref = str(getattr(spec, "frame_ref", "") or "")
        token = canvas.build_selection_context_token()
        if source_ref and current_source and source_ref != current_source:
            return NavigationOutcome(
                "stale", QCoreApplication.translate('SelectorCodeNavigation', "Представление относится к другому исходному изображению.")
            )
        if frame_ref and str(token.frame_ref or "") and frame_ref != str(token.frame_ref):
            return NavigationOutcome("stale", QCoreApplication.translate('SelectorCodeNavigation', "Представление относится к другому кадру."))
        controller = self.main_window.canvas_presentation_controller
        workspace = self.main_window.canvas_workspace
        pane_id = str(getattr(workspace, "PRIMARY_PANE_ID", "primary") or "primary")
        result = controller.assign(pane_id, spec.presentation_id)
        if not bool(getattr(result, "ok", False)):
            issue = getattr(result, "primary_issue", None)
            return NavigationOutcome(
                "blocked",
                str(getattr(issue, "message", "") or QCoreApplication.translate('SelectorCodeNavigation', "Не удалось назначить представление Canvas.")),
            )
        return self._revealed(QCoreApplication.translate('SelectorCodeNavigation', "Представление показано на Canvas."))


def install_code_navigation(main_window):
    """Install one live adapter and the InfoPanel entry action for this window."""

    existing = getattr(main_window, "selector_navigation_adapter", None)
    if isinstance(existing, SelectorNavigationAdapter):
        return existing
    adapter = SelectorNavigationAdapter(main_window)
    from ide_interaction.codegen.navigation.registry import register_selector

    main_window.selector_navigation_adapter = adapter
    main_window.code_navigation_adapter = adapter
    main_window._unregister_selector_navigation = register_selector(adapter)
    destroyed = getattr(main_window, "destroyed", None)
    if destroyed is not None:
        unregister = main_window._unregister_selector_navigation
        destroyed.connect(lambda *_args: unregister())
    panel = getattr(main_window, "info_panel_widget", None)
    signal = getattr(panel, "code_navigation_requested", None)
    if signal is not None:
        signal.connect(
            lambda subject, owner=main_window, endpoint=adapter: (
                _open_linked_code(owner, endpoint, subject)
            )
        )
    return adapter


def _open_linked_code(main_window, adapter: SelectorNavigationAdapter, subject: object) -> None:
    if not isinstance(subject, (tuple, list)) or len(subject) != 2:
        main_window.statusBar().showMessage(
            QCoreApplication.translate('SelectorCodeNavigation', "Выберите объект для перехода к коду."), 5000
        )
        return
    ref = adapter.ref_for_subject(str(subject[0]), subject[1])
    project_path = adapter.current_project_path()
    if ref is None or project_path is None:
        main_window.statusBar().showMessage(
            QCoreApplication.translate('SelectorCodeNavigation', "Сохраните проект и выберите объект для перехода к коду."), 5000
        )
        return
    try:
        from ide_interaction.codegen.workspace_entry import open_codegen_object

        location = resolve_code_project_location(project_path)
        window = open_codegen_object(
            location.workspace_root,
            ref,
            project_json=location.canonical_path,
            navigation_adapter=adapter,
            settings_manager=getattr(main_window, "settings_manager", None),
            parent=main_window,
        )
        main_window._code_navigation_window = window
    except Exception as error:
        logger.exception("Could not open linked code")
        main_window.statusBar().showMessage(
            str(error) or QCoreApplication.translate('SelectorCodeNavigation', "Не удалось открыть код."), 10000
        )


__all__ = [
    "SelectorNavigationAdapter",
    "install_code_navigation",
]

