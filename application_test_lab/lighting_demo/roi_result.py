"""Select the real ROI and verify the exact newly saved Lighting bitmap."""
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication

from ..guided_tour.visibility import reveal_item


def select_roi(nav):
    ex, selector = nav.ex, nav.ex.selector
    canvas = selector.canvas_controller
    element_id = str(canvas.last_roi_element_id or "")
    element = canvas.elements_map.get(element_id)
    if element is None:
        raise RuntimeError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "В учебном проекте отсутствует область урока освещения"))
    info = selector.info_panel_widget
    selector.info_dock_tabs.show_information()
    info.tabs.setCurrentWidget(info.elements_tab)
    info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
    tree = info.element_tree
    item = tree.element_item_map.get(element_id)
    if item is None:
        raise RuntimeError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "Область урока освещения отсутствует в дереве объектов"))
    yield from reveal_item(ex.presentation, tree, tree.indexFromItem(item))
    yield from ex.presentation.click(tree.viewport(), position=lambda: tree.visualItemRect(item).center())
    yield ex.wait(lambda: canvas.selection_subject is not None
                  and canvas.selection_subject.id == element_id
                  and selector.cv_panel_widget.context_ports.input.capture_selected_roi(
                      selector.cv_panel_widget) is not None,
                  QCoreApplication.translate("ApplicationTestLabCatalog",
                                             "Canvas выбрал область урока освещения"), 10)
    return element


def saved_result_evidence(element, request, expected_pixels, previous_runs, resolve_path, *, observe=None):
    entries = [entry for entry in element.image_series
               if entry.cv_run_id and entry.cv_run_id not in previous_runs
               and entry.cv_metadata.get("execution_recipe_hash") == request.execution_recipe_hash]
    if observe is not None:
        observe(element_id=str(element.id), execution_recipe_hash=request.execution_recipe_hash,
                matching_entries=len(entries), series_count=len(element.image_series),
                entries=[{"cv_run_id": entry.cv_run_id, "output_kind": entry.output_kind,
                          "execution_recipe_hash": entry.cv_metadata.get("execution_recipe_hash"),
                          "previous_run": entry.cv_run_id in previous_runs}
                         for entry in element.image_series[-10:]])
    if len(entries) != 1:
        raise AssertionError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "Область не содержит точный новый результат освещения"))
    entry = entries[0]
    if (entry.output_kind not in {"image", "preview", "cutout"}
            or entry.cv_metadata.get("run_id") != entry.cv_run_id):
        raise AssertionError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "Сохранённый результат освещения имеет другую идентичность"))
    path = Path(resolve_path(entry.image_path))
    pixels = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if pixels is None or not np.array_equal(pixels, expected_pixels):
        raise AssertionError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "Сохранённые пиксели освещения отличаются от принятого результата"))
    return {"element_id": str(element.id), "cv_run_id": entry.cv_run_id,
            "execution_recipe_hash": request.execution_recipe_hash,
            "output_kind": entry.output_kind, "file_sha256": sha256(path.read_bytes()).hexdigest()}
