"""Canvas dataset browser with its own assignment and relation summary."""

from PySide6.QtCore import QEvent, QItemSelectionModel, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.dataset_annotations import dataset_annotation
from screen_selector.selector.domain.dataset_relations import dataset_binding
from screen_selector.selector.ui.relation_type_presenter import relation_type_label
from ..dataset_area_model import DatasetAreaModel, SUBJECT_ROLE
from ..dataset_projection import area_dataset_key
from ..dataset_references import dataset_label


class DatasetAreasWidget(QWidget):
    element_selected = Signal(str)
    feature_selected = Signal(str)
    edge_selected = Signal(str)
    selection_set_requested = Signal(object)
    element_visibility_toggled = Signal(str, bool)
    feature_visibility_toggled = Signal(str, bool)
    context_menu_requested = Signal(str, object, object)
    _visibility_change_requested = Signal(str, str, bool, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("infoPanelDatasets")
        self._areas = {}
        self._features = {}
        self._elements = {}
        self._edges = {}
        self._datasets = {}
        self._hidden_elements = set()
        self._hidden_features = set()
        self._syncing = False
        self._active_element_id = ""
        self._active_dataset_key = None
        self._selection_elements = ()
        self._selection_features = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)
        self.hint_label = QLabel(self)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self.tree = QTreeView(self)
        self.tree.setObjectName("infoPanelDatasetAreas")
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.model = DatasetAreaModel(self.tree)
        self.tree.setModel(self.model)
        layout.addWidget(self.tree, 1)
        self.summary_label = QLabel(self)
        self.summary_label.setObjectName("infoPanelDatasetAreaSummary")
        self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        self.relations_label = QLabel(self)
        layout.addWidget(self.relations_label)
        self.relations = QListWidget(self)
        self.relations.setObjectName("infoPanelDatasetRelations")
        layout.addWidget(self.relations)
        self.tree.selectionModel().currentChanged.connect(self._on_current_changed)
        self.tree.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        self.model.visibility_changed.connect(self._on_visibility_changed)
        self._visibility_change_requested.connect(
            self._apply_visibility_change, Qt.ConnectionType.QueuedConnection
        )
        self.relations.itemClicked.connect(
            lambda item: self.edge_selected.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        self.retranslate_ui()

    def set_objects(
        self,
        areas,
        features,
        elements,
        edges,
        *,
        datasets=None,
        hidden_elements=(),
        hidden_features=(),
    ):
        self._areas = dict(areas)
        self._features = dict(features)
        self._elements = dict(elements)
        self._edges = dict(edges)
        self._datasets = dict(datasets or {})
        self._hidden_elements = set(hidden_elements or ())
        self._hidden_features = set(hidden_features or ())
        self._syncing = True
        current = self.tree.currentIndex().siblingAtColumn(0).data(SUBJECT_ROLE)
        try:
            with QSignalBlocker(self.tree.selectionModel()):
                self.model.rebuild(
                    self._areas,
                    self._features,
                    self._hidden_elements,
                    self._hidden_features,
                    self._datasets,
                )
                self.tree.header().setStretchLastSection(False)
                self.tree.header().setSectionResizeMode(
                    0, QHeaderView.ResizeMode.Stretch
                )
                self.tree.header().setSectionResizeMode(
                    1, QHeaderView.ResizeMode.ResizeToContents
                )
                self.tree.expandToDepth(1)
                if current and current[0] == "feature" and current[1] in self._features:
                    self.select_feature(current[1])
                elif self._active_element_id:
                    self.select_element(self._active_element_id)
                elif self._active_dataset_key in self._datasets:
                    self.select_dataset(self._active_dataset_key)
                else:
                    self._active_dataset_key = None
                if self._active_element_id and (
                    self._selection_elements or self._selection_features
                ):
                    self.set_selection_set(
                        self._selection_elements, self._selection_features
                    )
        finally:
            self._syncing = False
        self._update_summary()

    def contains_element(self, identity):
        return str(identity or "") in self._areas

    def contains_feature(self, identity):
        return str(identity or "") in self._features

    def current_subject(self) -> tuple[str, str] | None:
        subject = self.tree.currentIndex().siblingAtColumn(0).data(SUBJECT_ROLE)
        if (
            isinstance(subject, tuple)
            and len(subject) == 2
            and str(subject[0] or "") in {"dataset", "element", "feature"}
            and str(subject[1] or "")
        ):
            return str(subject[0]), str(subject[1])
        if self._active_dataset_key:
            return "dataset", str(self._active_dataset_key)
        if self._active_element_id:
            return "element", str(self._active_element_id)
        return None

    def select_element(self, identity):
        self._active_element_id = (
            str(identity or "") if self.contains_element(identity) else ""
        )
        self._active_dataset_key = None
        self.select_subject("element", self._active_element_id)
        self._update_summary()

    def select_dataset(self, key):
        self._active_element_id = ""
        self._active_dataset_key = key if key in self._datasets else None
        self.select_subject("dataset", key)
        self._update_summary()

    def select_feature(self, identity):
        feature = self._features.get(identity)
        if feature is not None:
            self.select_element(feature.owner_element_id)
            self.select_subject("feature", identity)

    def select_subject(self, kind, identity):
        index = self.model.subject_index(kind, identity)
        with QSignalBlocker(self.tree.selectionModel()):
            self.tree.selectionModel().setCurrentIndex(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            parent = index.parent()
            while parent.isValid():
                self.tree.expand(parent)
                parent = parent.parent()
            if index.isValid():
                self.tree.scrollTo(index)

    def set_selection_set(self, element_ids, feature_ids):
        self._selection_elements = tuple(element_ids)
        self._selection_features = tuple(feature_ids)
        with QSignalBlocker(self.tree.selectionModel()):
            self.tree.selectionModel().clearSelection()
            subjects = [("element", key) for key in element_ids] + [
                ("feature", key) for key in feature_ids
            ]
            if not subjects and self._active_element_id:
                subjects = [("element", self._active_element_id)]
            for kind, identity in subjects:
                index = self.model.subject_index(kind, identity)
                self.tree.selectionModel().select(
                    index,
                    QItemSelectionModel.SelectionFlag.Select
                    | QItemSelectionModel.SelectionFlag.Rows,
                )

    def _on_current_changed(self, current, _previous):
        if self._syncing or QApplication.keyboardModifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            return
        subject = current.siblingAtColumn(0).data(SUBJECT_ROLE)
        if not subject:
            return
        kind, identity = subject
        if kind in {"element", "feature"}:
            self.selection_set_requested.emit(
                {
                    "element_ids": [],
                    "feature_ids": [],
                    "anchor_kind": kind,
                    "anchor_id": identity,
                }
            )
        if kind == "dataset":
            self.select_dataset(identity)
        elif kind == "element":
            self._active_element_id = identity
            self._active_dataset_key = None
            self._update_summary()
            self.element_selected.emit(identity)
        elif kind == "feature":
            self.feature_selected.emit(identity)

    def _on_selection_changed(self, _selected, _deselected):
        if self._syncing or not QApplication.keyboardModifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            return
        subjects = [
            index.data(SUBJECT_ROLE)
            for index in self.tree.selectionModel().selectedRows()
            if index.data(SUBJECT_ROLE)
        ]
        current = self.tree.currentIndex().siblingAtColumn(0).data(SUBJECT_ROLE) or (
            "",
            "",
        )
        if current[0] not in {"element", "feature"}:
            return
        self.selection_set_requested.emit(
            {
                "element_ids": [
                    identity
                    for identity in self._selection_elements
                    if identity not in self._areas
                ]
                + [identity for kind, identity in subjects if kind == "element"],
                "feature_ids": [
                    identity
                    for identity in self._selection_features
                    if identity not in self._features
                ]
                + [identity for kind, identity in subjects if kind == "feature"],
                "anchor_kind": current[0],
                "anchor_id": current[1],
            }
        )

    def _on_visibility_changed(self, kind, identity, visible):
        if self._syncing:
            return
        objects = self._areas if kind == "element" else self._features
        source = objects.get(identity)
        if kind not in {"element", "feature"} or source is None:
            return
        # Rebuild only after the delegate's setData/editorEvent has unwound.
        # Queue canonical identities and values, never nodes or QModelIndex.
        self._visibility_change_requested.emit(kind, identity, visible, source)

    @Slot(str, str, bool, object)
    def _apply_visibility_change(self, kind, identity, visible, source):
        objects = self._areas if kind == "element" else self._features
        if objects.get(identity) is not source:
            # Removal, undo or a project switch may reuse the same numeric ID.
            return
        if kind == "element":
            self.element_visibility_toggled.emit(identity, visible)
        else:
            self.feature_visibility_toggled.emit(identity, visible)

    def _on_context_menu(self, position):
        index = self.tree.indexAt(position).siblingAtColumn(0)
        subject = index.data(SUBJECT_ROLE)
        if not subject or subject[0] != "element":
            return
        identities = [
            i.data(SUBJECT_ROLE)[1]
            for i in self.tree.selectionModel().selectedRows()
            if i.data(SUBJECT_ROLE) and i.data(SUBJECT_ROLE)[0] == "element"
        ]
        if subject[1] not in identities:
            identities = [subject[1]]
        self.context_menu_requested.emit(
            subject[1], identities, self.tree.viewport().mapToGlobal(position)
        )

    def _update_summary(self):
        element = self._areas.get(self._active_element_id)
        reference = self._datasets.get(self._active_dataset_key)
        if reference is not None:
            count = sum(
                area_dataset_key(area) == reference.key for area in self._areas.values()
            )
            self.summary_label.setText(
                self.tr(
                    "{dataset}\nОбластей на Canvas: {count}\nСвязь с моделью использует будущую основную модель этого датасета."
                ).format(dataset=dataset_label(reference), count=count)
            )
        elif element is None:
            self.summary_label.setText(self.tr("Выберите область датасета."))
        else:
            binding = dataset_binding(element)
            annotation = dataset_annotation(element)
            self.summary_label.setText(
                self.tr(
                    "Датасет: {dataset}\nКласс: {class_name}\nОбласть: {area}"
                ).format(
                    dataset=binding["name"] if binding else self.tr("ожидает импорта"),
                    class_name=(
                        annotation["class_name"] if annotation else self.tr("не указан")
                    ),
                    area=str(element.display_id or element.name or element.id),
                )
            )
        self.relations.clear()
        for edge_id, edge in self._edges.items():
            if not hasattr(edge, "source"):
                continue
            endpoints = (edge.source, edge.target)
            snapshots = edge.properties.get("dataset_model", {}).get("endpoints", {})
            related = element is not None and any(
                self._endpoint_area_id(endpoint) == element.id for endpoint in endpoints
            )
            if reference is not None:
                related = any(
                    binding["dataset_id"] == reference.dataset_id
                    for binding in snapshots.values()
                )
                if not snapshots:
                    related = any(
                        self._endpoint_area_id(endpoint) in self._areas
                        and area_dataset_key(
                            self._areas[self._endpoint_area_id(endpoint)]
                        )
                        == reference.key
                        for endpoint in endpoints
                    )
            if not related:
                continue
            source = self._endpoint_label(edge.source, snapshots.get("source"))
            target = self._endpoint_label(edge.target, snapshots.get("target"))
            item = QListWidgetItem(
                f"{relation_type_label(edge.edge_type)}: {source} → {target}"
            )
            item.setData(Qt.ItemDataRole.UserRole, edge_id)
            item.setToolTip(item.text())
            self.relations.addItem(item)
        self.relations_label.setVisible(self.relations.count() > 0)
        self.relations.setVisible(self.relations.count() > 0)
        self.relations.setMaximumHeight(
            self.fontMetrics().lineSpacing() * min(3, self.relations.count()) + 12
        )

    def _endpoint_area_id(self, endpoint):
        if endpoint.kind == "dataset_model":
            return next((key for key, area in self._areas.items() if area_dataset_key(area) == endpoint.id), None)
        if endpoint.kind.value == "element":
            return endpoint.id
        return getattr(self._features.get(endpoint.id), "owner_element_id", None)

    def _endpoint_label(self, endpoint, binding=None):
        if binding:
            return self.tr("Датасет: {name}").format(name=binding["name"])
        objects = self._elements if endpoint.kind.value == "element" else self._features
        value = objects.get(endpoint.id)
        return str(getattr(value, "name", "") or endpoint.id)

    def retranslate_ui(self):
        self.hint_label.setText(
            self.tr(
                "Области сгруппированы по датасету и классу. Флажок управляет видимостью на Canvas."
            )
        )
        self.tree.setAccessibleName(self.tr("Области датасетов"))
        self.relations_label.setText(self.tr("Связи"))
        self.relations.setAccessibleName(self.relations_label.text())
        self.set_objects(
            self._areas,
            self._features,
            self._elements,
            self._edges,
            datasets=self._datasets,
            hidden_elements=self._hidden_elements,
            hidden_features=self._hidden_features,
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
