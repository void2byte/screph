from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import get_artifact_storage
from screen_selector.selector.persistence.serializers import feature_asset_envelope_for_slot
from screen_selector.cv.widgets.flow_layout import FlowLayout


# Same user terms as the element graph; the stored kind and role stay raw.
_KIND_LABELS = {
    "pixel": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Пиксель"),
    "region": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Область"),
    "pattern": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Шаблон"),
    "region_grid": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Сетка областей"),
    "static_diff": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Разница изображений"),
}
_ROLE_LABELS = {
    "crop": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Фрагмент"),
    "mask": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Маска"),
    "preview": QT_TRANSLATE_NOOP("FeatureAssetsReviewWidget", "Превью"),
}
_RAW_VALUE_ROLE = Qt.ItemDataRole.UserRole + 1


class _ReviewPreviewLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_pixmap = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self.setWordWrap(True)
        self.setText(self.tr("Нет изображения"))
        self.setStyleSheet(
            "border: 1px solid palette(mid);"
            "background: palette(base);"
            "padding: 6px;"
        )

    def set_preview_source(self, source) -> None:
        if isinstance(source, QPixmap):
            self._source_pixmap = QPixmap(source)
        elif isinstance(source, QImage):
            self._source_pixmap = QPixmap.fromImage(source)
        else:
            self._source_pixmap = QPixmap()
        self._apply_scaled_pixmap()

    def retranslate_ui(self) -> None:
        self._apply_scaled_pixmap()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_scaled_pixmap()

    def _apply_scaled_pixmap(self) -> None:
        if self._source_pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self.tr("Нет изображения"))
            return
        self.setText("")
        self.setPixmap(
            self._source_pixmap.scaled(
                self.contentsRect().size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class FeatureAssetsReviewWidget(QWidget):
    feature_selected = Signal(str)
    open_asset_requested = Signal(str)
    refresh_requested = Signal()
    resave_feature_assets_requested = Signal(str)
    resave_problem_feature_assets_requested = Signal(object)
    refresh_source_images_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._item_payloads: dict[int, dict[str, Any]] = {}
        self._current_payload: dict[str, Any] = {}
        self._problem_feature_ids: set[str] = set()
        self._summary_counts: tuple[int, int, int] | None = None
        self._initial_splitter_sizes_applied = False
        self.setMinimumSize(0, 0)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self._init_ui()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        self.toolbar_widget = QWidget(self)
        toolbar = QVBoxLayout(self.toolbar_widget)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)
        self.summary_label = QLabel(self.toolbar_widget)
        self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_label.setMinimumWidth(0)
        self.summary_label.setWordWrap(True)
        self.summary_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.open_button = QPushButton(
            self.tr("Открыть файл"),
            self.toolbar_widget,
        )
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._emit_open_asset_requested)
        self.resave_button = QPushButton(
            self.tr("Пересохранить"),
            self.toolbar_widget,
        )
        self.resave_button.setEnabled(False)
        self.resave_button.clicked.connect(self._emit_resave_requested)
        self.resave_problem_button = QPushButton(
            self.tr("Пересохранить проблемные"),
            self.toolbar_widget,
        )
        self.resave_problem_button.setEnabled(False)
        self.resave_problem_button.clicked.connect(
            self._emit_resave_problem_requested
        )
        self.refresh_source_images_button = QPushButton(
            self.tr("Восстановить исходник"),
            self.toolbar_widget,
        )
        self.refresh_source_images_button.clicked.connect(
            self.refresh_source_images_requested.emit
        )
        self.refresh_button = QPushButton(
            self.tr("Обновить"),
            self.toolbar_widget,
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        # One wrapping action row; the summary gets its own line once it has text.
        self.summary_label.hide()
        toolbar.addWidget(self.summary_label)
        actions = FlowLayout()
        toolbar.addLayout(actions)
        for button in (
            self.refresh_button,
            self.open_button,
            self.resave_button,
            self.resave_problem_button,
            self.refresh_source_images_button,
        ):
            actions.addWidget(button)
        root.addWidget(self.toolbar_widget)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(6)
        self.assets_tree = QTreeWidget(self.main_splitter)
        self.assets_tree.setMinimumSize(0, 0)
        self.assets_tree.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self.assets_tree.setColumnCount(5)
        self.assets_tree.setHeaderLabels(
            [
                self.tr("Признак"),
                self.tr("Тип"),
                self.tr("Роль"),
                self.tr("Статус"),
                self.tr("Ссылка"),
            ]
        )
        self.assets_tree.setColumnWidth(0, 180)
        self.assets_tree.setColumnWidth(1, 130)
        self.assets_tree.setColumnWidth(2, 80)
        self.assets_tree.setColumnWidth(3, 150)
        self.assets_tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.assets_tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.main_splitter.addWidget(self.assets_tree)

        preview_panel = QWidget(self.main_splitter)
        preview_panel.setMinimumSize(0, 0)
        preview_panel.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(6, 0, 0, 0)
        preview_layout.setSpacing(0)
        self.preview_splitter = QSplitter(
            Qt.Orientation.Vertical,
            preview_panel,
        )
        self.preview_splitter.setChildrenCollapsible(False)
        self.preview_splitter.setHandleWidth(6)
        self.preview_label = _ReviewPreviewLabel(self.preview_splitter)
        self.details_view = QPlainTextEdit(self.preview_splitter)
        self.details_view.setReadOnly(True)
        self.details_view.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth,
        )
        self.details_view.setMinimumSize(0, 0)
        self.details_view.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self.preview_splitter.addWidget(self.preview_label)
        self.preview_splitter.addWidget(self.details_view)
        self.preview_splitter.setStretchFactor(0, 3)
        self.preview_splitter.setStretchFactor(1, 1)
        preview_layout.addWidget(self.preview_splitter, 1)
        self.preview_panel = preview_panel
        self.main_splitter.addWidget(preview_panel)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 2)
        root.addWidget(self.main_splitter, 1)
        self._apply_hints()

    def _apply_hints(self) -> None:
        for button, text in (
            (self.refresh_button, self.tr("Перечитать признаки и их файлы")),
            (self.open_button, self.tr("Открыть файл выбранного артефакта")),
            (self.resave_button, self.tr("Сохранить заново файлы выбранного признака")),
            (
                self.resave_problem_button,
                self.tr("Сохранить заново файлы всех признаков, которые требуют исправления"),
            ),
        ):
            button.setToolTip(text)
        self.details_view.setPlaceholderText(
            self.tr("Здесь появятся сведения о выбранном артефакте")
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._initial_splitter_sizes_applied:
            QTimer.singleShot(0, self._apply_initial_splitter_sizes)

    def _apply_initial_splitter_sizes(self) -> None:
        if self._initial_splitter_sizes_applied or not self.isVisible():
            return
        available = max(
            0,
            self.main_splitter.width() - self.main_splitter.handleWidth(),
        )
        if available <= 0:
            return
        tree_width = (available * 3) // 5
        self.main_splitter.setSizes((tree_width, available - tree_width))
        preview_available = max(
            0,
            self.preview_splitter.height() - self.preview_splitter.handleWidth(),
        )
        if preview_available > 0:
            image_height = (preview_available * 3) // 4
            self.preview_splitter.setSizes(
                (image_height, preview_available - image_height),
            )
        self._initial_splitter_sizes_applied = True

    def retranslate_ui(self) -> None:
        self.open_button.setText(self.tr("Открыть файл"))
        self.resave_button.setText(self.tr("Пересохранить"))
        self.resave_problem_button.setText(
            self.tr("Пересохранить проблемные")
        )
        self.refresh_source_images_button.setText(
            self.tr("Восстановить исходник")
        )
        self.refresh_button.setText(self.tr("Обновить"))
        self._apply_hints()
        self.assets_tree.setHeaderLabels(
            [
                self.tr("Признак"),
                self.tr("Тип"),
                self.tr("Роль"),
                self.tr("Статус"),
                self.tr("Ссылка"),
            ]
        )
        self.preview_label.retranslate_ui()
        self._render_summary()
        for index in range(self.assets_tree.topLevelItemCount()):
            item = self.assets_tree.topLevelItem(index)
            payload = self._item_payloads.get(id(item))
            if payload:
                item.setText(1, self._label(_KIND_LABELS, item.data(1, _RAW_VALUE_ROLE)))
                item.setText(2, self._label(_ROLE_LABELS, payload.get("role")))
                item.setText(3, self._state_label(payload))
        self._render_current_selection()

    def set_features(
        self,
        features: dict[str, ImagePrimitiveFeature] | None,
        *,
        project_file_path: str | None = None,
        data_manager=None,
    ) -> None:
        self.assets_tree.clear()
        self._item_payloads.clear()
        self._problem_feature_ids.clear()
        artifact_store = self._artifact_store(project_file_path)
        expected_source_hash = self._current_source_hash(data_manager)
        total_assets = 0
        stale_assets = 0
        problem_assets = 0
        for feature in list((features or {}).values()):
            if not isinstance(feature, ImagePrimitiveFeature):
                continue
            live_bundle = self._live_bundle(data_manager, feature)
            for role, ref_attr in (
                ("crop", "asset_ref"),
                ("mask", "mask_ref"),
                ("preview", "preview_ref"),
            ):
                payload = self._asset_payload(
                    feature,
                    role,
                    ref_attr,
                    artifact_store,
                    live_bundle,
                    expected_source_hash,
                )
                if not payload:
                    continue
                total_assets += 1
                if payload.get("stale"):
                    stale_assets += 1
                if payload.get("needs_repair"):
                    problem_assets += 1
                    self._problem_feature_ids.add(str(feature.id or ""))
                kind = self._kind_value(feature)
                item = QTreeWidgetItem(
                    [
                        str(feature.display_name or feature.id),
                        self._label(_KIND_LABELS, kind),
                        self._label(_ROLE_LABELS, role),
                        self._state_label(payload),
                        str(payload.get("ref") or ""),
                    ]
                )
                item.setData(0, Qt.ItemDataRole.UserRole, feature.id)
                item.setData(1, _RAW_VALUE_ROLE, kind)
                item.setData(2, _RAW_VALUE_ROLE, role)
                self.assets_tree.addTopLevelItem(item)
                self._item_payloads[id(item)] = payload
        self._summary_counts = (total_assets, stale_assets, problem_assets)
        self._render_summary()
        self.resave_problem_button.setEnabled(bool(self._problem_feature_ids))
        if total_assets == 0:
            self._render_current_selection()
        else:
            self.assets_tree.setCurrentItem(self.assets_tree.topLevelItem(0))
            self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        self._render_current_selection()

    def _render_summary(self) -> None:
        if self._summary_counts is None:
            return
        total_assets, stale_assets, problem_assets = self._summary_counts
        self.summary_label.show()
        self.summary_label.setText(
            self.tr(
                "Артефакты: {total}; устаревшие: {stale}; исправить: {repair}"
            ).format(
                total=total_assets,
                stale=stale_assets,
                repair=problem_assets,
            )
        )

    def _render_current_selection(self) -> None:
        item = self.assets_tree.currentItem()
        payload = self._item_payloads.get(id(item)) if item is not None else None
        if not payload:
            self._current_payload = {}
            self.preview_label.set_preview_source(None)
            self.details_view.setPlainText(
                self.tr("Нет артефактов признаков")
                if self._summary_counts is not None
                and self.assets_tree.topLevelItemCount() == 0
                else ""
            )
            self._update_action_buttons()
            return
        self._current_payload = dict(payload)
        self.preview_label.set_preview_source(
            payload.get("image") or payload.get("pixmap")
        )
        self.details_view.setPlainText(self._details_text(payload))
        self._update_action_buttons()

    def _details_text(self, payload: dict[str, Any]) -> str:
        details = [
            self._state_label(payload),
            str(payload.get("ref") or ""),
            str(payload.get("path") or ""),
            str(payload.get("sha256") or ""),
            str(payload.get("source_hash") or ""),
            str(payload.get("expected_source_hash") or ""),
            self._bbox_issue_text(str(payload.get("bbox_issue_code") or "")),
            self._hash_issue_text(str(payload.get("hash_issue_code") or "")),
            self._stale_reason_text(str(payload.get("stale_reason") or "")),
        ]
        return "\n".join(part for part in details if part)

    def _state_label(self, payload: dict[str, Any]) -> str:
        if payload.get("stale"):
            return self.tr("Устарел")
        if payload.get("bbox_issue_code") or payload.get("hash_issue_code"):
            return self.tr("Требует исправления")
        if payload.get("pixmap"):
            return self.tr("Сохранён")
        if payload.get("image"):
            return self.tr("Предпросмотр")
        return self.tr("Ссылка без файла")

    @staticmethod
    def _label(labels: dict[str, str], value) -> str:
        key = str(value or "")
        source = labels.get(key)
        if source is None:
            return key
        return QCoreApplication.translate("FeatureAssetsReviewWidget", source)

    def _bbox_issue_text(self, issue_code: str) -> str:
        if issue_code == "missing":
            return self.tr("Нет bbox_at_capture")
        if issue_code == "mismatch":
            return self.tr("bbox_at_capture не совпадает с геометрией")
        return ""

    def _hash_issue_text(self, issue_code: str) -> str:
        if issue_code == "missing":
            return self.tr("Нет source hash")
        if issue_code == "mismatch":
            return self.tr("source hash не совпадает")
        return ""

    def _stale_reason_text(self, reason_code: str) -> str:
        if reason_code == "source_changed":
            return self.tr("Исходное изображение изменилось")
        if reason_code == "grid_changed":
            return self.tr("Сетка изменилась")
        if reason_code == "geometry_moved":
            return self.tr("Геометрия перемещена")
        if reason_code == "geometry_resized":
            return self.tr("Размер геометрии изменён")
        if reason_code == "pattern_changed":
            return self.tr("Шаблон изменён")
        if reason_code == "target_changed":
            return self.tr("Целевой элемент изменён")
        if reason_code:
            return self.tr("Причина устаревания: {reason}").format(
                reason=reason_code
            )
        return ""

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        feature_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if feature_id:
            self.feature_selected.emit(feature_id)

    def _emit_open_asset_requested(self) -> None:
        path = str(self._current_payload.get("path") or "").strip()
        if path:
            self.open_asset_requested.emit(path)

    def _emit_resave_requested(self) -> None:
        feature_id = str(self._current_payload.get("feature_id") or "").strip()
        if feature_id:
            self.resave_feature_assets_requested.emit(feature_id)

    def _emit_resave_problem_requested(self) -> None:
        feature_ids = sorted(
            feature_id for feature_id in self._problem_feature_ids if feature_id
        )
        if feature_ids:
            self.resave_problem_feature_assets_requested.emit(feature_ids)

    def _update_action_buttons(self) -> None:
        path = str(self._current_payload.get("path") or "").strip()
        feature_id = str(self._current_payload.get("feature_id") or "").strip()
        self.open_button.setEnabled(bool(path))
        self.resave_button.setEnabled(bool(feature_id))
        self.resave_problem_button.setEnabled(bool(self._problem_feature_ids))

    def _asset_payload(
        self,
        feature: ImagePrimitiveFeature,
        role: str,
        ref_attr: str,
        artifact_store: ArtifactStore | None,
        live_bundle: dict[str, object],
        expected_source_hash: str = "",
    ) -> dict[str, Any]:
        envelope = feature_asset_envelope_for_slot(feature, role)
        meta = dict((feature.asset_meta or {}).get(role) or {})
        ref = str(
            envelope.get("ref")
            or envelope.get("artifact_ref")
            or getattr(feature, ref_attr, "")
            or meta.get("ref")
            or ""
        ).strip()
        source = envelope.get("source") if isinstance(envelope.get("source"), dict) else {}
        asset_bbox = self._normalized_bbox(
            envelope.get("bbox_at_capture")
            or source.get("bbox_at_capture")
            or meta.get("bbox_at_capture")
        )
        feature_bbox = self._feature_bbox(feature)
        bbox_issue_code = ""
        if feature_bbox:
            if asset_bbox is None:
                bbox_issue_code = "missing"
            elif asset_bbox != feature_bbox:
                bbox_issue_code = "mismatch"
        source_hash = (
            envelope.get("created_from_screenshot_sha256")
            or envelope.get("created_from_source_image_hash")
            or source.get("created_from_screenshot_sha256")
            or source.get("created_from_source_image_hash")
            or meta.get("created_from_screenshot_sha256")
            or meta.get("created_from_source_image_hash")
            or ""
        )
        expected_hash = str(expected_source_hash or "").strip()
        hash_issue_code = ""
        if expected_hash:
            if not str(source_hash or "").strip():
                hash_issue_code = "missing"
            elif str(source_hash or "").strip() != expected_hash:
                hash_issue_code = "mismatch"
        payload: dict[str, Any] = {
            "feature_id": feature.id,
            "role": role,
            "ref": ref,
            "stale": bool(envelope.get("stale", meta.get("stale", False))),
            "stale_reason": envelope.get("stale_reason", meta.get("stale_reason", "")),
            "sha256": envelope.get("sha256", meta.get("sha256", "")),
            "source_hash": source_hash,
            "expected_source_hash": expected_hash,
            "bbox_issue_code": bbox_issue_code,
            "hash_issue_code": hash_issue_code,
        }
        payload["needs_repair"] = bool(
            payload["stale"] or bbox_issue_code or hash_issue_code
        )
        if ref and artifact_store is not None:
            try:
                resolved = artifact_store.resolve_ref(ref)
                if resolved.exists():
                    pixmap = QPixmap(str(resolved))
                    if not pixmap.isNull():
                        payload["pixmap"] = pixmap
                    payload["path"] = str(resolved)
            except Exception:
                pass
        envelope_path = str(envelope.get("path") or meta.get("path") or "").strip()
        if envelope_path and not payload.get("path"):
            try:
                candidate = Path(envelope_path)
                if candidate.exists():
                    pixmap = QPixmap(str(candidate))
                    if not pixmap.isNull():
                        payload["pixmap"] = pixmap
                    payload["path"] = str(candidate)
            except Exception:
                pass
        if role in live_bundle and not payload.get("pixmap"):
            payload["image"] = live_bundle[role]
        if not (payload.get("pixmap") or payload.get("image") or ref):
            return {}
        return payload

    @staticmethod
    def _artifact_store(project_file_path: str | None) -> ArtifactStore | None:
        if not project_file_path:
            return None
        try:
            _artifact_dir_name, artifact_dir_path = get_artifact_storage(
                str(project_file_path)
            )
            return ArtifactStore(Path(artifact_dir_path))
        except Exception:
            return None

    @staticmethod
    def _live_bundle(data_manager, feature: ImagePrimitiveFeature) -> dict[str, object]:
        if data_manager is None or not hasattr(data_manager, "build_feature_asset_preview_bundle"):
            return {}
        try:
            bundle = data_manager.build_feature_asset_preview_bundle(feature)
            return bundle if isinstance(bundle, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _current_source_hash(data_manager) -> str:
        if data_manager is None or not hasattr(data_manager, "get_current_capture_context"):
            return ""
        try:
            context = data_manager.get_current_capture_context()
        except Exception:
            return ""
        if not isinstance(context, dict):
            return ""
        return str(context.get("source_image_hash") or "").strip()

    @staticmethod
    def _kind_value(feature: ImagePrimitiveFeature) -> str:
        kind = feature.kind
        if isinstance(kind, FeatureKind):
            return kind.value
        return str(kind or "")

    @staticmethod
    def _feature_bbox(feature: ImagePrimitiveFeature) -> dict[str, int] | None:
        geometry = getattr(feature, "geometry", None)
        if geometry is None:
            return None
        bbox = dict(getattr(geometry, "bbox", {}) or {})
        try:
            return {
                "x": int(bbox.get("x", getattr(geometry, "x", 0)) or 0),
                "y": int(bbox.get("y", getattr(geometry, "y", 0)) or 0),
                "w": int(
                    bbox.get("w", bbox.get("width", getattr(geometry, "w", 0))) or 0
                ),
                "h": int(
                    bbox.get("h", bbox.get("height", getattr(geometry, "h", 0))) or 0
                ),
            }
        except Exception:
            return None

    @staticmethod
    def _normalized_bbox(value: Any) -> dict[str, int] | None:
        if not isinstance(value, dict):
            return None
        try:
            return {
                "x": int(value.get("x", 0) or 0),
                "y": int(value.get("y", 0) or 0),
                "w": int(value.get("w", value.get("width", 0)) or 0),
                "h": int(value.get("h", value.get("height", 0)) or 0),
            }
        except Exception:
            return None
