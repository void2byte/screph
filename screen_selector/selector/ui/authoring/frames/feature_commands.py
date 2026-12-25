"""Feature-specific reuse operations in the common object menu."""

from PySide6.QtCore import QCoreApplication
from screen_selector.selector.ui.context_menu import add_owned_submenu
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.frames.context import edit_reason


def add_feature_commands(menu, controller, feature_id):
    owner = controller.feature_controller
    feature = controller.features_cache.get(feature_id)
    if feature is None:
        return
    branch = add_owned_submenu(
        menu, QCoreApplication.translate("FrameActions", "Создать на основе признака")
    )
    branch.addAction(
        QCoreApplication.translate("FeatureController", "Сделать шаблоном")
    ).triggered.connect(lambda: owner.convert_feature_to_pattern(feature_id))
    branch.addAction(
        QCoreApplication.translate("FeatureController", "Создать сетку из области")
    ).triggered.connect(lambda: owner.create_grid_from_feature(feature_id))
    titles = (
        ("grow", QCoreApplication.translate("FeatureController", "Расширить...")),
        ("inset", QCoreApplication.translate("FeatureController", "Сжать внутрь...")),
        ("left", QCoreApplication.translate("FeatureController", "Слева...")),
        ("right", QCoreApplication.translate("FeatureController", "Справа...")),
        ("above", QCoreApplication.translate("FeatureController", "Выше...")),
        ("below", QCoreApplication.translate("FeatureController", "Ниже...")),
    )
    derived = add_owned_submenu(
        branch, QCoreApplication.translate("FeatureController", "Производная область")
    )
    for operation, title in titles:
        derived.addAction(title).triggered.connect(
            lambda _checked=False, op=operation: owner._create_derived_region_with_prompt(
                feature_id, op
            )
        )
    reason = edit_reason(controller, (SelectionSubject.feature(feature_id),))
    branch.setEnabled(not reason)
    branch.menuAction().setToolTip(reason)
    other = [
        s.id
        for s in controller.selection_set
        if s.kind.value == "feature" and s.id != feature_id
    ]
    if len(other) == 1:
        branch.addAction(
            QCoreApplication.translate("FeatureController", "Static diff с выбранным")
        ).triggered.connect(
            lambda: owner.create_static_diff_feature(other[0], feature_id)
        )
