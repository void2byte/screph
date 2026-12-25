"""Dataset model resets invalidate indices and cannot pollute later Qt menus."""

from PySide6.QtCore import QPersistentModelIndex, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QAbstractItemModelTester
from PySide6.QtWidgets import QMenu

from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.dataset_area_model import DatasetAreaModel
from screen_selector.selector.ui.info_panel.dataset_projection import inspector_objects


def test_dataset_rebuilds_invalidate_indices_and_preserve_model_contract(qapp):
    model = DatasetAreaModel()
    tester = QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Warning)
    frame = ScreenElement(10, 20, 70, 90, id="1", properties={"learning_dataset": {
        "format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:test",
        "task_ref": "classification.single_label.v1", "name": "Test",
    }})
    projection = inspector_objects({frame.id: frame})
    for _ in range(20):
        model.rebuild(projection.dataset_areas, {}, set(), set(), projection.datasets)
        old = QPersistentModelIndex(model.subject_index("element", frame.id))
        assert old.isValid()
        assert old.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
        model.rebuild({}, {}, set(), set(), {})
        assert not old.isValid()
        assert not model.subjects
        menu = QMenu()
        assert all(isinstance(menu.addAction("Action"), QAction) for _ in range(60))
    assert tester.model() is model
