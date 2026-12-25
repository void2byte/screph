"""Show the selected asset's feature owner and source in the real InfoPanel."""
from PySide6.QtCore import QCoreApplication, Qt

from ..guided_tour.visibility import reveal_item


def feature_metadata(nav, field):
    ex, selector = nav.ex, nav.selector
    asset = selector.feature_assets_review_widget.assets_tree.currentItem()
    feature_id = str(asset.data(0, Qt.ItemDataRole.UserRole) or "") if asset else ""
    if feature_id not in ex.canvas.features_map:
        raise RuntimeError(QCoreApplication.translate(
            "ApplicationTestLabCatalog", "Не выбран сохранённый признак обзорного проекта"))
    nav._activate_selector()
    info = selector.info_panel_widget
    selector.info_dock_tabs.show_information()
    info.show_element_tree_tab()
    properties = info.feature_properties
    if str(getattr(properties._current_feature, "id", "")) != feature_id:
        tree = info.element_tree
        item = tree.element_item_map.get(feature_id)
        if item is None:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Признак отсутствует в дереве объектов"))
        yield from reveal_item(ex.presentation, tree, tree.indexFromItem(item))
        yield from ex.presentation.click(
            tree.viewport(), position=lambda: tree.visualItemRect(item).center())
    yield ex.wait(lambda: properties.isVisible()
                  and str(getattr(properties._current_feature, "id", "")) == feature_id,
                  QCoreApplication.translate("ApplicationTestLabCatalog",
                                             "InfoPanel показала свойства выбранного признака"), 10)
    return properties.owner_label if field == "owner" else properties.source_label
