"""Inspector widget for primitive image features."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, QT_TR_NOOP, Signal
from PySide6.QtGui import QImage, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.features import (
    FeatureKind,
    FeatureMatch,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import Edge
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.context_menu import popup_context_menu
from ui_common.agent_ui_hooks import add_message_action


class _WrappingMetadataLabel(QLabel):
    """Keep complete technical identifiers while allowing character wrapping."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def minimumSizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        # A technical identifier has no useful word boundary. Its smallest
        # indivisible unit is a glyph, rather than the complete ID or path.
        glyph_width = max(
            (metrics.horizontalAdvance(char) for char in self.text()),
            default=metrics.horizontalAdvance("M"),
        )
        return QSize(glyph_width, metrics.height())

    def heightForWidth(self, width: int) -> int:
        rect = self.fontMetrics().boundingRect(
            QRect(0, 0, max(width, self.minimumSizeHint().width()), self.fontMetrics().height()),
            int(Qt.TextFlag.TextWrapAnywhere), self.text(),
        )
        return max(self.fontMetrics().height(), rect.height())

    def setText(self, text: str) -> None:
        super().setText(text)
        self._sync_content_height()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_content_height()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._sync_content_height()

    def _sync_content_height(self) -> None:
        self.setMinimumHeight(self.heightForWidth(self.width()))

    def paintEvent(self, event) -> None:
        with QPainter(self) as painter:
            self.style().drawItemText(
                painter, self.contentsRect(),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop) | int(Qt.TextFlag.TextWrapAnywhere),
                self.palette(), self.isEnabled(), self.text(),
                QPalette.ColorRole.WindowText,
            )


class _PreviewImageLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_pixmap = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(144)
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

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_scaled_pixmap()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._apply_scaled_pixmap()

    def _apply_scaled_pixmap(self) -> None:
        if self._source_pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self.tr("Нет изображения"))
            return
        size = self.contentsRect().size()
        if size.width() <= 0 or size.height() <= 0:
            self.setPixmap(self._source_pixmap)
            self.setText("")
            return
        self.setText("")
        self.setPixmap(
            self._source_pixmap.scaled(
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class FeaturePropertiesWidget(QWidget):
    name_changed = Signal(str)
    description_changed = Signal(str)
    owner_attach_requested = Signal()
    owner_detach_requested = Signal()
    source_attach_current_requested = Signal()
    source_clear_requested = Signal()
    pattern_similarity_changed = Signal(float)
    pattern_exact_changed = Signal(bool)
    pattern_resize_changed = Signal(float)
    grid_rows_changed = Signal(int)
    grid_cols_changed = Signal(int)
    match_selected = Signal(object)
    match_create_requested = Signal()
    match_create_from_element_requested = Signal()
    match_delete_requested = Signal(str)
    match_kind_changed = Signal(str, str)
    match_score_changed = Signal(str, float)
    match_description_changed = Signal(str, str)
    relation_selected = Signal(str)
    relation_endpoint_selected = Signal(object)
    issue_action_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._match_item_map: dict[str, QTreeWidgetItem] = {}
        self._matches_cache: dict[str, FeatureMatch] = {}
        self._selected_match_id: str | None = None
        self._selected_relation_id: str | None = None
        self._selected_relation_endpoint: SelectionSubject | None = None
        self._current_feature: ImagePrimitiveFeature | None = None
        self._edited_match_id: str | None = None
        self._asset_preview_cache: dict[str, dict[str, object]] = {}
        self._form_labels: list[tuple[QLabel, str]] = []
        self._active_selector_mode = ""
        self._init_ui()
        self.retranslate_ui()
        self.set_feature(None)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        form_group = QGroupBox(self.tr("Свойства признака"), self)
        self.form_group = form_group
        form = QFormLayout(form_group)
        form.setContentsMargins(8, 8, 8, 8)
        form.setSpacing(6)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.name_edit = QLineEdit(form_group)
        self.name_edit.editingFinished.connect(
            lambda: self.name_changed.emit(self.name_edit.text())
        )
        self._add_form_row(form, QT_TR_NOOP("Имя"), self.name_edit)

        self.description_edit = QTextEdit(form_group)
        self.description_edit.setMinimumHeight(72)
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setObjectName("featureDescriptionEdit")
        self.description_edit.setPlaceholderText(
            self.tr("Опишите, как этот признак использовать при генерации кода.")
        )
        self.description_edit.textChanged.connect(
            lambda: self.description_changed.emit(
                self.description_edit.toPlainText()
            )
        )
        self._add_form_row(form, QT_TR_NOOP("Описание для генерации"), None)
        form.addRow(self.description_edit)

        self.kind_label = QLabel(form_group)
        self._add_form_row(form, QT_TR_NOOP("Тип"), self.kind_label)

        self.authoring_mode_label = QLabel(form_group)
        self._add_form_row(form, QT_TR_NOOP("Режим создания"), self.authoring_mode_label)

        self.mode_scope_label = QLabel(form_group)
        self._add_form_row(form, QT_TR_NOOP("Статус режима"), self.mode_scope_label)

        self.owner_label = _WrappingMetadataLabel(form_group)
        self.owner_label.setWordWrap(True)
        owner_row = QWidget(form_group)
        owner_layout = QVBoxLayout(owner_row)
        owner_layout.setContentsMargins(0, 0, 0, 0)
        owner_layout.setSpacing(4)
        owner_layout.addWidget(self.owner_label)
        owner_actions = QHBoxLayout()
        owner_actions.setContentsMargins(0, 0, 0, 0)
        owner_actions.setSpacing(6)
        self.owner_attach_button = QPushButton(
            self.tr("Привязать"),
            owner_row,
        )
        self.owner_attach_button.clicked.connect(self.owner_attach_requested.emit)
        self.owner_detach_button = QPushButton(
            self.tr("Отвязать"),
            owner_row,
        )
        self.owner_detach_button.clicked.connect(self.owner_detach_requested.emit)
        owner_actions.addWidget(self.owner_attach_button)
        owner_actions.addWidget(self.owner_detach_button)
        owner_actions.addStretch(1)
        owner_layout.addLayout(owner_actions)
        self._add_form_row(form, QT_TR_NOOP("Владелец"), None)
        form.addRow(owner_row)

        self.source_label = _WrappingMetadataLabel(form_group)
        self.source_label.setWordWrap(True)
        source_row = QWidget(form_group)
        source_layout = QVBoxLayout(source_row)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.setSpacing(4)
        source_layout.addWidget(self.source_label)
        source_actions = QHBoxLayout()
        source_actions.setContentsMargins(0, 0, 0, 0)
        source_actions.setSpacing(6)
        self.source_attach_current_button = QPushButton(
            self.tr("Текущий источник"),
            source_row,
        )
        self.source_attach_current_button.clicked.connect(
            self.source_attach_current_requested.emit
        )
        self.source_clear_button = QPushButton(
            self.tr("Очистить"),
            source_row,
        )
        self.source_clear_button.clicked.connect(self.source_clear_requested.emit)
        source_actions.addWidget(self.source_attach_current_button)
        source_actions.addWidget(self.source_clear_button)
        source_actions.addStretch(1)
        source_layout.addLayout(source_actions)
        self._add_form_row(form, QT_TR_NOOP("Источник"), None)
        form.addRow(source_row)

        self.geometry_label = QLabel(form_group)
        self.geometry_label.setWordWrap(True)
        self._add_form_row(form, QT_TR_NOOP("Геометрия"), self.geometry_label)

        self.color_label = QLabel(form_group)
        self.color_label.setWordWrap(True)
        self._add_form_row(form, QT_TR_NOOP("Цвет"), self.color_label)

        self.target_label = QLabel(form_group)
        self.target_label.setWordWrap(True)
        self._add_form_row(form, QT_TR_NOOP("Цель"), self.target_label)

        layout.addWidget(form_group)

        self.pattern_group = QGroupBox(self.tr("Шаблон"), self)
        pattern_form = QFormLayout(self.pattern_group)
        pattern_form.setContentsMargins(8, 8, 8, 8)
        pattern_form.setSpacing(6)
        pattern_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        pattern_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.similarity_spin = QDoubleSpinBox(self.pattern_group)
        self.similarity_spin.setRange(0.0, 1.0)
        self.similarity_spin.setSingleStep(0.01)
        self.similarity_spin.setDecimals(2)
        self.similarity_spin.valueChanged.connect(self.pattern_similarity_changed.emit)
        self._add_form_row(pattern_form, QT_TR_NOOP("Сходство"), self.similarity_spin)

        self.exact_checkbox = QCheckBox(self.pattern_group)
        self.exact_checkbox.toggled.connect(self.pattern_exact_changed.emit)
        self._add_form_row(pattern_form, QT_TR_NOOP("Точное совпадение"), self.exact_checkbox)

        self.resize_spin = QDoubleSpinBox(self.pattern_group)
        self.resize_spin.setRange(0.25, 4.0)
        self.resize_spin.setSingleStep(0.05)
        self.resize_spin.setDecimals(2)
        self.resize_spin.valueChanged.connect(self.pattern_resize_changed.emit)
        self._add_form_row(pattern_form, QT_TR_NOOP("Масштаб"), self.resize_spin)
        layout.addWidget(self.pattern_group)

        self.grid_group = QGroupBox(self.tr("Сетка"), self)
        grid_layout = QHBoxLayout(self.grid_group)
        grid_layout.setContentsMargins(8, 8, 8, 8)
        self.rows_spin = QSpinBox(self.grid_group)
        self.rows_spin.setRange(1, 64)
        self.rows_spin.valueChanged.connect(self.grid_rows_changed.emit)
        self.cols_spin = QSpinBox(self.grid_group)
        self.cols_spin.setRange(1, 64)
        self.cols_spin.valueChanged.connect(self.grid_cols_changed.emit)
        self.rows_label = QLabel(self.tr("Строки"), self.grid_group)
        grid_layout.addWidget(self.rows_label)
        grid_layout.addWidget(self.rows_spin)
        self.cols_label = QLabel(self.tr("Столбцы"), self.grid_group)
        grid_layout.addWidget(self.cols_label)
        grid_layout.addWidget(self.cols_spin)
        layout.addWidget(self.grid_group)

        self.relations_group = QGroupBox(self.tr("Связи признака"), self)
        relations_layout = QVBoxLayout(self.relations_group)
        relations_layout.setContentsMargins(8, 8, 8, 8)
        relations_layout.setSpacing(6)
        relation_actions = QHBoxLayout()
        relation_actions.setContentsMargins(0, 0, 0, 0)
        relation_actions.setSpacing(6)
        self.relation_open_button = QPushButton(
            self.tr("Открыть связь"),
            self.relations_group,
        )
        self.relation_open_button.clicked.connect(
            self._emit_relation_selected
        )
        self.relation_endpoint_button = QPushButton(
            self.tr("К объекту"),
            self.relations_group,
        )
        self.relation_endpoint_button.clicked.connect(
            self._emit_relation_endpoint_selected
        )
        relation_actions.addWidget(self.relation_open_button)
        relation_actions.addWidget(self.relation_endpoint_button)
        relation_actions.addStretch(1)
        relations_layout.addLayout(relation_actions)

        self.relations_tree = QTreeWidget(self.relations_group)
        self.relations_tree.setColumnCount(3)
        self.relations_tree.setHeaderLabels(
            [self.tr("Направление"), self.tr("Тип"), self.tr("Объект")]
        )
        self.relations_tree.setColumnWidth(0, 90)
        self.relations_tree.setColumnWidth(1, 105)
        self.relations_tree.setMinimumHeight(105)
        self.relations_tree.itemClicked.connect(
            self._on_relation_item_clicked
        )
        self.relations_tree.itemDoubleClicked.connect(
            lambda _item, _column: self._emit_relation_selected()
        )
        self.relations_hint_label = QLabel(self.relations_group)
        self.relations_hint_label.setWordWrap(True)
        relations_layout.addWidget(self.relations_hint_label)
        relations_layout.addWidget(self.relations_tree)
        layout.addWidget(self.relations_group)

        self.issues_group = QGroupBox(self.tr("Проблемы признака"), self)
        issues_layout = QVBoxLayout(self.issues_group)
        issues_layout.setContentsMargins(8, 8, 8, 8)
        issues_layout.setSpacing(6)
        issue_actions = QHBoxLayout()
        issue_actions.setContentsMargins(0, 0, 0, 0)
        issue_actions.setSpacing(6)
        self.issue_action_button = QPushButton(
            self.tr("Исправить проблему"),
            self.issues_group,
        )
        self.issue_action_button.setEnabled(False)
        self.issue_action_button.clicked.connect(
            self._emit_issue_action_requested
        )
        issue_actions.addWidget(self.issue_action_button)
        issue_actions.addStretch(1)
        issues_layout.addLayout(issue_actions)
        self.issue_action_hint_label = QLabel(
            self.tr("Выберите проблему для исправления."),
            self.issues_group,
        )
        self.issue_action_hint_label.setWordWrap(True)
        issues_layout.addWidget(self.issue_action_hint_label)
        self.issue_action_result_label = QLabel("", self.issues_group)
        self.issue_action_result_label.setWordWrap(True)
        self.issue_action_result_label.setVisible(False)
        issues_layout.addWidget(self.issue_action_result_label)
        self.issues_tree = QTreeWidget(self.issues_group)
        self.issues_tree.setColumnCount(3)
        self.issues_tree.setHeaderLabels(
            [self.tr("Уровень"), self.tr("Код"), self.tr("Детали")]
        )
        self.issues_tree.setColumnWidth(0, 80)
        self.issues_tree.setColumnWidth(1, 180)
        self.issues_tree.setMinimumHeight(96)
        self.issues_tree.itemSelectionChanged.connect(
            self._sync_issue_actions
        )
        issues_layout.addWidget(self.issues_tree)
        layout.addWidget(self.issues_group)
        self.issues_group.setVisible(False)

        self.asset_group = QGroupBox(self.tr("Артефакты признака"), self)
        asset_layout = QVBoxLayout(self.asset_group)
        asset_layout.setContentsMargins(8, 8, 8, 8)
        asset_layout.setSpacing(6)
        self.asset_tabs = QTabWidget(self.asset_group)
        self._asset_tab_indices: dict[str, int] = {}
        self._asset_image_labels: dict[str, _PreviewImageLabel] = {}
        self._asset_text_labels: dict[str, QLabel] = {}
        for key, title in (
            ("crop", self.tr("Crop")),
            ("mask", self.tr("Mask")),
            ("preview", self.tr("Preview")),
        ):
            tab = QWidget(self.asset_tabs)
            tab_layout = QVBoxLayout(tab)
            tab_layout.setContentsMargins(0, 0, 0, 0)
            tab_layout.setSpacing(6)
            image_label = _PreviewImageLabel(tab)
            tab_layout.addWidget(image_label)
            text_label = QLabel(tab)
            text_label.setWordWrap(True)
            text_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            tab_layout.addWidget(text_label)
            index = self.asset_tabs.addTab(tab, title)
            self._asset_tab_indices[key] = index
            self._asset_image_labels[key] = image_label
            self._asset_text_labels[key] = text_label
        asset_layout.addWidget(self.asset_tabs)
        layout.addWidget(self.asset_group)

        self.matches_group = QGroupBox(self.tr("Совпадения"), self)
        matches_layout = QVBoxLayout(self.matches_group)
        matches_layout.setContentsMargins(8, 8, 8, 8)
        matches_layout.setSpacing(6)

        match_actions = QHBoxLayout()
        match_actions.setContentsMargins(0, 0, 0, 0)
        match_actions.setSpacing(6)
        self.match_create_button = QPushButton(self.tr("По признаку"), self.matches_group)
        self.match_create_button.clicked.connect(self.match_create_requested.emit)
        self.match_create_from_element_button = QPushButton(
            self.tr("Из элемента"),
            self.matches_group,
        )
        self.match_create_from_element_button.clicked.connect(
            self.match_create_from_element_requested.emit
        )
        self.match_delete_button = QPushButton(self.tr("Удалить"), self.matches_group)
        self.match_delete_button.clicked.connect(self._emit_match_delete_requested)
        match_actions.addWidget(self.match_create_button)
        match_actions.addWidget(self.match_create_from_element_button)
        match_actions.addWidget(self.match_delete_button)
        match_actions.addStretch(1)
        matches_layout.addLayout(match_actions)

        self.matches_tree = QTreeWidget(self.matches_group)
        self.matches_tree.setColumnCount(3)
        self.matches_tree.setHeaderLabels(
            [self.tr("Тип"), self.tr("Score"), self.tr("BBox")]
        )
        self.matches_tree.setColumnWidth(0, 110)
        self.matches_tree.setColumnWidth(1, 60)
        self.matches_tree.setMinimumHeight(120)
        self.matches_tree.itemClicked.connect(self._on_match_item_clicked)
        self.matches_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.matches_tree.customContextMenuRequested.connect(self._show_match_menu)
        self.matches_hint_label = QLabel(self.matches_group)
        self.matches_hint_label.setWordWrap(True)
        matches_layout.addWidget(self.matches_hint_label)
        matches_layout.addWidget(self.matches_tree)

        self.match_editor_group = QGroupBox(self.tr("Параметры match"), self.matches_group)
        match_form = QFormLayout(self.match_editor_group)
        match_form.setContentsMargins(8, 8, 8, 8)
        match_form.setSpacing(6)
        match_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        match_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.match_kind_edit = QLineEdit(self.match_editor_group)
        self.match_kind_edit.editingFinished.connect(self._emit_match_kind_changed)
        self._add_form_row(match_form, QT_TR_NOOP("Вид"), self.match_kind_edit)

        self.match_score_spin = QDoubleSpinBox(self.match_editor_group)
        self.match_score_spin.setRange(0.0, 1.0)
        self.match_score_spin.setDecimals(3)
        self.match_score_spin.setSingleStep(0.01)
        self.match_score_spin.valueChanged.connect(self._emit_match_score_changed)
        self._add_form_row(match_form, QT_TR_NOOP("Score"), self.match_score_spin)

        self.match_source_label = QLabel(self.match_editor_group)
        self.match_source_label.setWordWrap(True)
        self._add_form_row(match_form, QT_TR_NOOP("Источник"), self.match_source_label)

        self.match_bbox_label = QLabel(self.match_editor_group)
        self.match_bbox_label.setWordWrap(True)
        self._add_form_row(match_form, QT_TR_NOOP("BBox"), self.match_bbox_label)

        self.match_target_label = QLabel(self.match_editor_group)
        self.match_target_label.setWordWrap(True)
        self._add_form_row(match_form, QT_TR_NOOP("Target"), self.match_target_label)

        self.match_description_edit = QTextEdit(self.match_editor_group)
        self.match_description_edit.setMinimumHeight(64)
        self.match_description_edit.setAcceptRichText(False)
        self.match_description_edit.setObjectName("featureMatchDescriptionEdit")
        self.match_description_edit.textChanged.connect(
            self._emit_match_description_changed
        )
        self._add_form_row(match_form, QT_TR_NOOP("Описание"), self.match_description_edit)
        matches_layout.addWidget(self.match_editor_group)

        layout.addWidget(self.matches_group)

        self.json_group = QGroupBox(self.tr("JSON в результате"), self)
        json_layout = QVBoxLayout(self.json_group)
        json_layout.setContentsMargins(8, 8, 8, 8)
        json_layout.setSpacing(6)
        self.json_preview = QPlainTextEdit(self.json_group)
        self.json_preview.setReadOnly(True)
        self.json_preview.setMinimumHeight(120)
        self.json_preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        json_layout.addWidget(self.json_preview)
        layout.addWidget(self.json_group)

        for label in (
            self.kind_label, self.authoring_mode_label, self.mode_scope_label,
            self.owner_label, self.source_label, self.geometry_label,
            self.color_label, self.target_label, self.match_source_label,
            self.match_bbox_label, self.match_target_label,
        ):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addStretch(1)

    def _add_form_row(self, form: QFormLayout, source: str, field: QWidget | None) -> None:
        label = QLabel(self.tr(source), form.parentWidget())
        label.setWordWrap(True)
        self._form_labels.append((label, source))
        if field is None:
            form.addRow(label)
        else:
            label.setBuddy(field)
            form.addRow(label, field)

    def retranslate_ui(self) -> None:
        for label, source in self._form_labels:
            label.setText(self.tr(source))
        for group, source in (
            (self.form_group, "Свойства признака"),
            (self.pattern_group, "Шаблон"),
            (self.grid_group, "Сетка"),
            (self.relations_group, "Связи признака"),
            (self.issues_group, "Проблемы признака"),
            (self.asset_group, "Артефакты признака"),
            (self.matches_group, "Совпадения"),
            (self.match_editor_group, "Параметры match"),
            (self.json_group, "JSON в результате"),
        ):
            group.setTitle(self.tr(source))
        for name, text, tooltip in (
            ("owner_attach_button", self.tr("Привязать"), self.tr("Привязать к выбранному элементу")),
            ("owner_detach_button", self.tr("Отвязать"), self.tr("Отвязать владельца")),
            ("source_attach_current_button", self.tr("Текущий источник"), self.tr("Привязать текущий источник")),
            ("source_clear_button", self.tr("Очистить"), self.tr("Очистить источник")),
            ("relation_open_button", self.tr("Открыть связь"), self.tr("Открыть выбранную связь")),
            ("relation_endpoint_button", self.tr("К объекту"), self.tr("Перейти к объекту выбранной связи")),
            ("match_create_button", self.tr("По признаку"), self.tr("Создать совпадение по признаку")),
            ("match_create_from_element_button", self.tr("Из элемента"), self.tr("Создать совпадение из выбранного элемента")),
            ("match_delete_button", self.tr("Удалить"), self.tr("Удалить выбранное совпадение")),
            ("issue_action_button", self.tr("Исправить проблему"), self.tr("Исправить выбранную проблему")),
        ):
            button = getattr(self, name)
            button.setText(text)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            if not button.objectName():
                button.setObjectName(name)
        self.rows_label.setText(self.tr("Строки"))
        self.cols_label.setText(self.tr("Столбцы"))
        self.name_edit.setObjectName("featureNameEdit")
        self.description_edit.setPlaceholderText(
            self.tr("Опишите, как этот признак использовать при генерации кода.")
        )
        self.description_edit.setAccessibleName(self.tr("Описание для генерации"))
        self.match_description_edit.setAccessibleName(self.tr("Описание совпадения"))
        self.matches_hint_label.setText(self.tr("Совпадений пока нет. Создайте по признаку или из элемента."))
        self.relations_hint_label.setText(self.tr("У признака пока нет связей."))
        self.matches_tree.setHeaderLabels([self.tr("Тип"), self.tr("Score"), self.tr("BBox")])
        self.relations_tree.setHeaderLabels([self.tr("Направление"), self.tr("Тип"), self.tr("Объект")])
        self.issues_tree.setHeaderLabels([self.tr("Уровень"), self.tr("Код"), self.tr("Детали")])
        for index in range(self.relations_tree.topLevelItemCount()):
            item = self.relations_tree.topLevelItem(index)
            item.setText(0, self.tr(item.data(0, Qt.ItemDataRole.UserRole + 1)))
        for index in range(self.issues_tree.topLevelItemCount()):
            item = self.issues_tree.topLevelItem(index)
            if item.text(1) == "ok":
                item.setText(2, self.tr("Ошибок нет"))
        for key, source in (("crop", "Crop"), ("mask", "Mask"), ("preview", "Preview")):
            self.asset_tabs.setTabText(self._asset_tab_indices[key], self.tr(source))
        if self._current_feature is not None:
            self._set_mode_provenance(self._current_feature, self._active_selector_mode)
            self._set_owner(self._current_feature)
            self._set_source(self._current_feature)
        self._sync_issue_actions()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def set_enabled_state(self, enabled: bool) -> None:
        self.setEnabled(bool(enabled))

    def set_feature(
        self,
        feature: ImagePrimitiveFeature | None,
        *,
        active_selector_mode: str = "",
    ) -> None:
        self.clear_repair_result()
        blockers = [
            QSignalBlocker(self.name_edit),
            QSignalBlocker(self.description_edit),
            QSignalBlocker(self.similarity_spin),
            QSignalBlocker(self.exact_checkbox),
            QSignalBlocker(self.resize_spin),
            QSignalBlocker(self.rows_spin),
            QSignalBlocker(self.cols_spin),
        ]
        if feature is None:
            self._current_feature = None
            self.name_edit.setText("")
            self.description_edit.setPlainText("")
            self.kind_label.setText("")
            self.authoring_mode_label.setText("")
            self.mode_scope_label.setText("")
            self.mode_scope_label.setStyleSheet("")
            self.owner_label.setText("")
            self.owner_label.setToolTip("")
            self.owner_attach_button.setEnabled(False)
            self.owner_detach_button.setEnabled(False)
            self.source_label.setText("")
            self.source_label.setToolTip("")
            self.source_attach_current_button.setEnabled(False)
            self.source_clear_button.setEnabled(False)
            self.geometry_label.setText("")
            self.color_label.setText("")
            self.target_label.setText("")
            self.json_preview.setPlainText("")
            self.pattern_group.setVisible(False)
            self.grid_group.setVisible(False)
            self.set_asset_previews(None)
            self.set_matches(None)
            self.set_relations(None, None)
            self.set_issues(None)
            self.set_enabled_state(False)
            del blockers
            return

        same_feature = (
            self._current_feature is not None
            and self._current_feature.id == feature.id
        )
        self._current_feature = feature
        self._active_selector_mode = active_selector_mode
        self.set_enabled_state(True)
        kind = feature.kind if isinstance(feature.kind, FeatureKind) else FeatureKind.from_string(str(feature.kind))
        if not same_feature or self.name_edit.text() != (feature.name or ""):
            self.name_edit.setText(feature.name or "")
        description = feature.description_human or ""
        if not same_feature or self.description_edit.toPlainText() != description:
            self.description_edit.setPlainText(description)
        self.kind_label.setText(kind.value)
        self._set_mode_provenance(feature, active_selector_mode)
        self._set_owner(feature)
        self._set_source(feature)
        self.geometry_label.setText(self._format_geometry(feature))
        self.color_label.setText(self._format_color(feature))
        self.target_label.setText(self._format_target(feature))

        self.pattern_group.setVisible(kind == FeatureKind.PATTERN)
        pattern = dict(feature.pattern or {})
        self.similarity_spin.setValue(float(pattern.get("similarity", 0.8) or 0.8))
        self.exact_checkbox.setChecked(bool(pattern.get("exact", False)))
        self.resize_spin.setValue(float(pattern.get("resize_factor", 1.0) or 1.0))

        self.grid_group.setVisible(kind == FeatureKind.REGION_GRID)
        grid = dict(feature.grid or {})
        self.rows_spin.setValue(int(grid.get("rows", 3) or 3))
        self.cols_spin.setValue(int(grid.get("cols", 3) or 3))
        del blockers

    def _set_mode_provenance(
        self,
        feature: ImagePrimitiveFeature,
        active_selector_mode: str,
    ) -> None:
        authoring_mode = str(feature.authoring_selector_mode or "").strip()
        active_mode = str(active_selector_mode or "").strip()
        self.authoring_mode_label.setText(
            authoring_mode or self.tr("Не задан")
        )
        if not authoring_mode:
            self.mode_scope_label.setText(
                self.tr("Происхождение не задано")
            )
            color = "#64748B"
        elif authoring_mode == active_mode:
            self.mode_scope_label.setText(self.tr("Активный"))
            color = "#15803D"
        else:
            self.mode_scope_label.setText(
                self.tr("Другой режим (активный: {mode})").format(
                    mode=active_mode or self.tr("не задан"),
                )
            )
            color = "#B45309"
        self.mode_scope_label.setStyleSheet(
            f"font-weight: 600; color: {color};"
        )

    def _set_owner(self, feature: ImagePrimitiveFeature) -> None:
        owner_id = str(getattr(feature, "owner_element_id", "") or "").strip()
        self.owner_label.setText(owner_id or self.tr("Не задан"))
        self.owner_label.setToolTip(self.owner_label.text())
        self.owner_attach_button.setEnabled(True)
        self.owner_detach_button.setEnabled(bool(owner_id))

    def _set_source(self, feature: ImagePrimitiveFeature) -> None:
        source = dict(getattr(feature, "source", {}) or {})
        source_id = str(
            source.get("source_image_id")
            or source.get("source_screenshot_id")
            or source.get("screenshot_id")
            or ""
        ).strip()
        source_ref = str(
            source.get("source_image_ref")
            or source.get("artifact_ref")
            or source.get("ref")
            or source.get("path")
            or ""
        ).strip()
        source_hash = str(
            source.get("source_image_sha256")
            or source.get("source_image_hash")
            or source.get("sha256")
            or ""
        ).strip()
        parts = []
        if source_id:
            parts.append(f"id={source_id}")
        if source_ref:
            parts.append(f"ref={source_ref}")
        if source_hash:
            parts.append(f"sha256={source_hash[:12]}")
        self.source_label.setText("; ".join(parts) or self.tr("Не задан"))
        self.source_label.setToolTip(self.source_label.text())
        self.source_attach_current_button.setEnabled(True)
        self.source_clear_button.setEnabled(bool(parts))

    def set_json_preview(self, text: str) -> None:
        self.json_preview.setPlainText(str(text or ""))

    def set_relations(
        self,
        feature_id: str | None,
        relations: list[Edge] | None,
    ) -> None:
        self.relations_tree.clear()
        self._selected_relation_id = None
        self._selected_relation_endpoint = None
        resolved_feature_id = str(feature_id or "").strip()
        for edge in list(relations or []):
            if not isinstance(edge, Edge):
                continue
            if (
                edge.source.kind == SelectionSubjectKind.FEATURE
                and edge.source.id == resolved_feature_id
            ):
                direction_source = QT_TR_NOOP("Исходящая")
                endpoint = edge.target
            elif (
                edge.target.kind == SelectionSubjectKind.FEATURE
                and edge.target.id == resolved_feature_id
            ):
                direction_source = QT_TR_NOOP("Входящая")
                endpoint = edge.source
            else:
                continue
            item = QTreeWidgetItem(
                [
                    self.tr(direction_source),
                    edge.edge_type.value,
                    f"{endpoint.kind.value}:{endpoint.id}",
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, edge.id)
            item.setData(0, Qt.ItemDataRole.UserRole + 1, direction_source)
            item.setData(
                2,
                Qt.ItemDataRole.UserRole,
                endpoint if endpoint.kind == "dataset_model" else SelectionSubject(endpoint.kind.value, endpoint.id),
            )
            self.relations_tree.addTopLevelItem(item)
        has_relations = self.relations_tree.topLevelItemCount() > 0
        self.relations_tree.setVisible(has_relations)
        self.relations_hint_label.setVisible(not has_relations)
        self.relations_group.setVisible(relations is not None)
        self._sync_relation_actions()

    def set_issues(self, issues: list[object] | None) -> None:
        self.issues_tree.clear()
        self.issue_action_button.setEnabled(False)
        if issues is None:
            self.issues_group.setVisible(False)
            return
        issue_list = list(issues or [])
        if not issue_list:
            item = QTreeWidgetItem(["", "ok", self.tr("Ошибок нет")])
            item.setData(1, Qt.ItemDataRole.UserRole, "")
            self.issues_tree.addTopLevelItem(item)
        for issue in issue_list:
            if isinstance(issue, dict):
                severity = str(issue.get("severity") or "")
                code = str(issue.get("code") or "")
                details = str(issue.get("details") or "")
            else:
                severity_value = getattr(issue, "severity", "")
                severity = str(getattr(severity_value, "value", severity_value) or "")
                code = str(getattr(issue, "code", "") or "")
                details = str(getattr(issue, "details", "") or "")
            item = QTreeWidgetItem([severity, code, details])
            item.setData(1, Qt.ItemDataRole.UserRole, code)
            self.issues_tree.addTopLevelItem(item)
        if self.issues_tree.topLevelItemCount() > 0:
            self.issues_tree.setCurrentItem(self.issues_tree.topLevelItem(0))
        self.issues_group.setVisible(True)
        self._sync_issue_actions()
        if not self.issue_action_result_label.isHidden():
            self._refresh_repair_result_remaining_issues()

    def set_repair_result(self, result: object, remaining_issues: list[object] | None = None) -> None:
        payload = self._repair_result_payload(result)
        text = self._format_repair_result(payload, remaining_issues)
        self.issue_action_result_label.setText(text)
        self.issue_action_result_label.setVisible(bool(text))

    def clear_repair_result(self) -> None:
        self.issue_action_result_label.setText("")
        self.issue_action_result_label.setVisible(False)

    def _refresh_repair_result_remaining_issues(self) -> None:
        text = self.issue_action_result_label.text()
        if not text:
            return
        lines = [
            line
            for line in text.splitlines()
            if not line.startswith(self.tr("Осталось проблем:"))
        ]
        lines.append(
            self.tr("Осталось проблем: {count}").format(
                count=self._issue_count_excluding_ok(),
            )
        )
        self.issue_action_result_label.setText("\n".join(lines))

    def _issue_count_excluding_ok(self) -> int:
        count = 0
        for index in range(self.issues_tree.topLevelItemCount()):
            item = self.issues_tree.topLevelItem(index)
            code = str(
                item.data(1, Qt.ItemDataRole.UserRole) or item.text(1) or ""
            ).strip()
            if code and code != "ok":
                count += 1
        return count

    def _repair_result_payload(self, result: object) -> dict[str, object]:
        if result is None:
            return {}
        if isinstance(result, dict):
            return dict(result)
        as_dict = getattr(result, "as_dict", None)
        if callable(as_dict):
            try:
                payload = as_dict()
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                return dict(payload)
        return {
            "ok": bool(result),
            "error": str(getattr(result, "error", "") or ""),
            "artifact_refs": list(getattr(result, "artifact_refs", ()) or ()),
            "source_images": list(getattr(result, "source_images", ()) or ()),
            "report": dict(getattr(result, "report", {}) or {}),
        }

    def _format_repair_result(
        self,
        payload: dict[str, object],
        remaining_issues: list[object] | None,
    ) -> str:
        if not payload:
            return self.tr("Результат восстановления недоступен.")
        ok = bool(payload.get("ok"))
        lines = [
            self.tr("Результат восстановления: {status}").format(
                status=self.tr("ok") if ok else self.tr("error")
            )
        ]
        error = str(payload.get("error") or "").strip()
        if error:
            lines.append(self.tr("Ошибка: {error}").format(error=error))
        refs = [
            str(ref or "").strip()
            for ref in list(payload.get("artifact_refs") or [])
            if str(ref or "").strip()
        ]
        if not refs:
            for source in list(payload.get("source_images") or []):
                if isinstance(source, dict):
                    ref = str(
                        source.get("path")
                        or source.get("source_image_ref")
                        or source.get("ref")
                        or ""
                    ).strip()
                    if ref:
                        refs.append(ref)
        if refs:
            lines.append(self.tr("Записанные refs: {refs}").format(refs=", ".join(refs)))
        report = dict(payload.get("report") or {})
        report_errors = self._write_report_messages(report, "errors")
        if report_errors:
            lines.append(
                self.tr("Ошибки записи: {errors}").format(
                    errors="; ".join(report_errors)
                )
            )
        remaining_count = (
            len(list(remaining_issues or []))
            if remaining_issues is not None
            else self._issue_count_excluding_ok()
        )
        lines.append(
            self.tr("Осталось проблем: {count}").format(count=remaining_count)
        )
        return "\n".join(lines)

    @staticmethod
    def _write_report_messages(report: dict[str, object], key: str) -> list[str]:
        messages: list[str] = []
        for item in list(report.get(key) or []):
            if isinstance(item, dict):
                message = str(
                    item.get("message")
                    or item.get("kind")
                    or item.get("error")
                    or ""
                ).strip()
            else:
                message = str(item or "").strip()
            if message:
                messages.append(message)
        return messages

    def _selected_issue_code(self) -> str:
        item = self.issues_tree.currentItem()
        if item is None:
            return ""
        return str(
            item.data(1, Qt.ItemDataRole.UserRole) or item.text(1) or ""
        ).strip()

    def select_first_issue_code(self, codes: set[str] | list[str] | tuple[str, ...]) -> bool:
        wanted = {str(code or "").strip() for code in codes if str(code or "").strip()}
        if not wanted:
            return False
        for index in range(self.issues_tree.topLevelItemCount()):
            item = self.issues_tree.topLevelItem(index)
            code = str(
                item.data(1, Qt.ItemDataRole.UserRole) or item.text(1) or ""
            ).strip()
            if code in wanted:
                self.issues_tree.setCurrentItem(item)
                self._sync_issue_actions()
                return True
        return False

    def _sync_issue_actions(self) -> None:
        code = self._selected_issue_code()
        self.issue_action_button.setEnabled(code in self._actionable_issue_codes())
        self.issue_action_hint_label.setText(self._issue_action_hint(code))

    def _issue_action_hint(self, code: str) -> str:
        if not code or code == "ok":
            return self.tr("Выберите проблему для исправления.")
        if code in self._source_issue_codes():
            source_preview = self._source_repair_preview()
            if source_preview:
                return self.tr(
                    "Действие: восстановить исходные изображения проекта.\n"
                    "Источник: {source}"
                ).format(source=source_preview)
            return self.tr(
                "Действие: восстановить исходные изображения проекта.\n"
                "Источник признака не задан."
            )
        if code in self._asset_issue_codes():
            return self.tr(
                "Действие: пересохранить артефакты выбранного признака.\n"
                "Slots: {slots}\n"
                "Refs: {refs}"
            ).format(
                slots=self._asset_repair_slots_preview(),
                refs=self._asset_repair_refs_preview(),
            )
        return self.tr(
            "Автоматическое исправление недоступно для выбранной проблемы."
        )

    def _source_repair_preview(self) -> str:
        feature = self._current_feature
        source = dict(getattr(feature, "source", {}) or {}) if feature else {}
        source_id = str(
            source.get("source_image_id")
            or source.get("source_screenshot_id")
            or source.get("screenshot_id")
            or ""
        ).strip()
        source_ref = str(
            source.get("source_image_ref")
            or source.get("artifact_ref")
            or source.get("ref")
            or source.get("path")
            or ""
        ).strip()
        source_hash = str(
            source.get("source_image_sha256")
            or source.get("source_image_hash")
            or source.get("sha256")
            or ""
        ).strip()
        parts = []
        if source_id:
            parts.append(f"id={source_id}")
        if source_ref:
            parts.append(f"ref={source_ref}")
        if source_hash:
            parts.append(f"sha256={source_hash[:12]}")
        return "; ".join(parts)

    def _asset_repair_slots_preview(self) -> str:
        slots = set(self._asset_preview_cache)
        feature = self._current_feature
        asset_meta = dict(getattr(feature, "asset_meta", {}) or {}) if feature else {}
        slots.update(
            str(slot or "").strip()
            for slot, meta in asset_meta.items()
            if str(slot or "").strip() and isinstance(meta, dict)
        )
        if not slots:
            slots.update(("crop", "mask", "preview"))
        return ", ".join(sorted(slots))

    def _asset_repair_refs_preview(self) -> str:
        refs: list[str] = []
        seen: set[str] = set()
        feature = self._current_feature
        asset_meta = dict(getattr(feature, "asset_meta", {}) or {}) if feature else {}
        sources: list[dict[str, object]] = []
        for meta in asset_meta.values():
            if isinstance(meta, dict):
                sources.append(meta)
        sources.extend(dict(entry) for entry in self._asset_preview_cache.values())
        for entry in sources:
            ref = str(
                entry.get("ref")
                or entry.get("artifact_ref")
                or entry.get("path")
                or ""
            ).strip()
            if ref and ref not in seen:
                seen.add(ref)
                refs.append(ref)
        return ", ".join(refs) if refs else self.tr("нет сохраненных refs")

    @staticmethod
    def _actionable_issue_codes() -> set[str]:
        return (
            FeaturePropertiesWidget._asset_issue_codes()
            | FeaturePropertiesWidget._source_issue_codes()
        )

    @staticmethod
    def _asset_issue_codes() -> set[str]:
        return {
            "feature_asset_ref_missing",
            "feature_asset_stale",
            "feature_asset_source_bbox_missing",
            "feature_asset_source_hash_mismatch",
            "feature_asset_source_hash_missing",
            "feature_asset_geometry_mismatch",
            "feature_pattern_crop_missing",
        }

    @staticmethod
    def _source_issue_codes() -> set[str]:
        return {
            "feature_source_image_hash_mismatch",
            "feature_source_image_missing",
            "feature_source_snapshot_missing",
        }

    def _emit_issue_action_requested(self) -> None:
        code = self._selected_issue_code()
        if code:
            self.issue_action_requested.emit(code)

    def set_asset_previews(self, previews: dict[str, dict[str, object]] | None) -> None:
        payload = dict(previews or {})
        self._asset_preview_cache = {
            str(key): dict(value)
            for key, value in payload.items()
            if isinstance(value, dict)
        }
        has_any = False
        first_visible_index = -1
        for key in ("crop", "mask", "preview"):
            tab_index = self._asset_tab_indices[key]
            entry = dict(payload.get(key) or {})
            source = entry.get("pixmap")
            if source is None:
                source = entry.get("image")
            self._asset_image_labels[key].set_preview_source(source)
            text_parts = [
                str(entry.get("status") or "").strip(),
                str(entry.get("ref") or "").strip(),
                str(entry.get("path") or "").strip(),
            ]
            text = "\n".join(part for part in text_parts if part)
            self._asset_text_labels[key].setText(text)
            tab_visible = source is not None or bool(text)
            self.asset_tabs.setTabEnabled(tab_index, tab_visible)
            if tab_visible and first_visible_index < 0:
                first_visible_index = tab_index
            has_any = has_any or tab_visible
        self.asset_group.setVisible(has_any)
        if has_any and first_visible_index >= 0:
            self.asset_tabs.setCurrentIndex(first_visible_index)

    def set_matches(
        self,
        matches: list[FeatureMatch] | None,
        selected_match_id: str | None = None,
    ) -> None:
        blockers = [
            QSignalBlocker(self.matches_tree),
            QSignalBlocker(self.match_kind_edit),
            QSignalBlocker(self.match_score_spin),
            QSignalBlocker(self.match_description_edit),
        ]
        self.matches_tree.clear()
        self._match_item_map.clear()
        self._matches_cache = {}
        self._selected_match_id = None

        match_list = list(matches or [])
        for match in match_list:
            if not isinstance(match, FeatureMatch):
                continue
            bbox = dict(match.bbox or {})
            bbox_text = (
                f"{bbox.get('x', 0)},{bbox.get('y', 0)} "
                f"{bbox.get('w', 0)}x{bbox.get('h', 0)}"
            )
            item = QTreeWidgetItem(
                [
                    str(match.kind or "manual_match"),
                    f"{float(match.score):.3f}",
                    bbox_text,
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, match.id)
            self.matches_tree.addTopLevelItem(item)
            self._match_item_map[match.id] = item
            self._matches_cache[match.id] = match

        resolved_selected_id = str(selected_match_id or "").strip() or None
        if resolved_selected_id not in self._match_item_map and match_list:
            resolved_selected_id = match_list[0].id

        has_matches = bool(self._match_item_map)
        self.matches_tree.setVisible(has_matches)
        self.matches_hint_label.setVisible(not has_matches)
        self.matches_group.setVisible(matches is not None)
        self.match_create_button.setEnabled(True)
        self.match_create_from_element_button.setEnabled(True)
        self.match_delete_button.setEnabled(bool(resolved_selected_id))
        self._set_selected_match(resolved_selected_id, emit_signal=False)
        del blockers

    @staticmethod
    def _format_geometry(feature: ImagePrimitiveFeature) -> str:
        kind = (
            feature.kind
            if isinstance(feature.kind, FeatureKind)
            else FeatureKind.from_string(str(feature.kind))
        )
        if kind == FeatureKind.STATIC_DIFF:
            diff = dict(feature.diff or {})
            return (
                f"static_diff: base={feature.base_feature_id}, "
                f"compare={feature.compare_feature_id}, "
                f"diff={diff.get('diff_percent', 0)}%"
            )
        geometry = feature.geometry
        if geometry is None:
            if feature.point is not None:
                return f"x={feature.point.x}, y={feature.point.y}"
            return ""
        return (
            f"{geometry.type}: x={geometry.x}, y={geometry.y}, "
            f"w={geometry.w}, h={geometry.h}"
        )

    @staticmethod
    def _format_color(feature: ImagePrimitiveFeature) -> str:
        color = dict(feature.color or {})
        if not color:
            summary = dict(feature.summary or {})
            mean = summary.get("mean_rgb")
            if mean:
                return f"mean={mean}"
            return ""
        return f"{color.get('hex', '')}  rgb={color.get('rgb', [])}"

    @staticmethod
    def _format_target(feature: ImagePrimitiveFeature) -> str:
        target = feature.target_point
        if target is None:
            return ""
        offset = dict(feature.target_offset or {})
        return f"x={target.x}, y={target.y}, dx={offset.get('dx', 0)}, dy={offset.get('dy', 0)}"

    def _show_match_menu(self, position) -> None:
        item = self.matches_tree.itemAt(position)
        if item is None:
            return
        menu = QMenu(self.matches_tree)
        add_message_action(menu, self, [
            {"object_kind": "match", "id": item.data(0, Qt.ItemDataRole.UserRole)}])
        if menu.isEmpty():
            menu.deleteLater()
        else:
            popup_context_menu(menu, self.matches_tree.viewport().mapToGlobal(position))

    def _on_match_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        match_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "").strip() or None
        self._set_selected_match(match_id, emit_signal=True)

    def _on_relation_item_clicked(
        self,
        item: QTreeWidgetItem,
        _column: int,
    ) -> None:
        self._selected_relation_id = str(
            item.data(0, Qt.ItemDataRole.UserRole) or ""
        ).strip() or None
        subject = item.data(2, Qt.ItemDataRole.UserRole)
        self._selected_relation_endpoint = (
            subject if isinstance(subject, SelectionSubject) else None
        )
        self._sync_relation_actions()

    def _sync_relation_actions(self) -> None:
        self.relation_open_button.setEnabled(
            bool(self._selected_relation_id)
        )
        self.relation_endpoint_button.setEnabled(
            self._selected_relation_endpoint is not None
        )

    def _emit_relation_selected(self) -> None:
        if self._selected_relation_id:
            self.relation_selected.emit(self._selected_relation_id)

    def _emit_relation_endpoint_selected(self) -> None:
        if self._selected_relation_endpoint is not None:
            self.relation_endpoint_selected.emit(
                self._selected_relation_endpoint
            )

    def _set_selected_match(
        self,
        match_id: str | None,
        *,
        emit_signal: bool,
    ) -> None:
        self._selected_match_id = match_id
        if match_id and match_id in self._match_item_map:
            self.matches_tree.setCurrentItem(self._match_item_map[match_id])
        else:
            self.matches_tree.setCurrentItem(None)
        match = self._matches_cache.get(match_id or "")
        self._populate_match_editor(match)
        self.match_delete_button.setEnabled(match is not None)
        if emit_signal:
            self.match_selected.emit(match_id)

    def _populate_match_editor(self, match: FeatureMatch | None) -> None:
        blockers = [
            QSignalBlocker(self.match_kind_edit),
            QSignalBlocker(self.match_score_spin),
            QSignalBlocker(self.match_description_edit),
        ]
        same_match = match is not None and self._edited_match_id == match.id
        self._edited_match_id = match.id if match is not None else None
        if match is None:
            self.match_kind_edit.setText("")
            self.match_score_spin.setValue(1.0)
            self.match_source_label.setText("")
            self.match_bbox_label.setText("")
            self.match_target_label.setText("")
            self.match_description_edit.setPlainText("")
            self.match_editor_group.setEnabled(False)
            self.match_editor_group.setVisible(False)
            del blockers
            return

        bbox = dict(match.bbox or {})
        target = match.target_point
        kind_text = str(match.kind or "manual_match")
        if not same_match or self.match_kind_edit.text() != kind_text:
            self.match_kind_edit.setText(kind_text)
        self.match_score_spin.setValue(float(match.score))
        self.match_source_label.setText(str(match.source or "manual_selection"))
        self.match_bbox_label.setText(
            f"x={bbox.get('x', 0)}, y={bbox.get('y', 0)}, "
            f"w={bbox.get('w', 0)}, h={bbox.get('h', 0)}"
        )
        self.match_target_label.setText(
            ""
            if target is None
            else self.tr("x={x}, y={y}, пространство={space}").format(
                x=target.x,
                y=target.y,
                space=target.space.value,
            )
        )
        description = str(match.description_human or "")
        if not same_match or self.match_description_edit.toPlainText() != description:
            self.match_description_edit.setPlainText(description)
        self.match_editor_group.setEnabled(True)
        self.match_editor_group.setVisible(True)
        del blockers

    def _emit_match_delete_requested(self) -> None:
        if self._selected_match_id:
            self.match_delete_requested.emit(self._selected_match_id)

    def _emit_match_kind_changed(self) -> None:
        if self._selected_match_id:
            self.match_kind_changed.emit(
                self._selected_match_id,
                self.match_kind_edit.text(),
            )

    def _emit_match_score_changed(self, value: float) -> None:
        if self._selected_match_id:
            self.match_score_changed.emit(self._selected_match_id, float(value))

    def _emit_match_description_changed(self) -> None:
        if self._selected_match_id:
            self.match_description_changed.emit(
                self._selected_match_id,
                self.match_description_edit.toPlainText(),
            )
