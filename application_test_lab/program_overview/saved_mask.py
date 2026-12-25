"""Show a persisted CV run through the selected object's real output gallery."""
from PySide6.QtCore import QCoreApplication

from ..guided_tour.mask_focus import _mask_tile, _tile_preview
from ..guided_tour.visibility import reveal_item


def saved_mask_preview(nav):
    ex, selector = nav.ex, nav.selector
    candidates = [
        (element, entry.cv_run_id)
        for element in ex.canvas.elements_map.values()
        for entry in element.image_series
        if entry.cv_run_id and entry.output_kind == "mask"
    ]
    if not candidates:
        raise RuntimeError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "В обзорном проекте нет сохранённого результата CV"))
    element, run_id = min(candidates, key=lambda row: (
        (row[0].x2 - row[0].x1) * (row[0].y2 - row[0].y1)))
    nav._activate_selector()
    info = selector.info_panel_widget
    selector.info_dock_tabs.show_information()
    info.tabs.setCurrentWidget(info.elements_tab)
    info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
    if _tile_preview(_mask_tile(selector, run_id)) is None:
        tree = info.element_tree
        item = tree.element_item_map.get(str(element.id))
        if item is None:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Владелец результата CV отсутствует в дереве объектов"))
        yield from reveal_item(ex.presentation, tree, tree.indexFromItem(item))
        yield from ex.presentation.click(
            tree.viewport(), position=lambda: tree.visualItemRect(item).center())
    yield ex.wait(lambda: _tile_preview(_mask_tile(selector, run_id)) is not None,
                  QCoreApplication.translate("ApplicationTestLabCatalog",
                                             "InfoPanel показала сохранённую маску обзорного CV run"), 10)
    preview = _tile_preview(_mask_tile(selector, run_id))
    evidence = {"element_id": str(element.id), "cv_run_id": run_id, "kind": "mask"}
    rows = ex.final_evidence.setdefault("overview_saved_results", [])
    if evidence not in rows:
        rows.append(evidence)
    return preview
