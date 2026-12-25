"""Shared Canvas/inspector actions with explicit owner and copy semantics."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication, QPointF

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.context_menu import add_owned_submenu
from screen_selector.selector.ui.canvas.interaction.visibility import (
    visibility_explanation,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    require_geometry_source,
)
from screen_selector.selector.ui.canvas.adapters.source_navigation import (
    open_object_source,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    describe_subject,
    select_subject,
    subjects_at_point,
)


def create_feature_from_element(controller, element_id):
    element = controller.elements_cache.get(str(element_id))
    if element is None or not require_geometry_source(controller, (element,)):
        return False
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        name=element.name,
        description_human=element.description_human,
        geometry=FeatureGeometry.from_geometry_v1(element.geometry_v1),
        properties={
            key: deepcopy(value)
            for key, value in element.properties.items()
            if key.startswith("geometry_")
        },
    )
    gateway = controller._project_mutation_gateway()
    if gateway is None:
        return False
    return gateway.run_feature_presence_mutation(
        feature.id,
        lambda: controller.feature_controller.add_feature_programmatically(feature),
        label=QCoreApplication.translate(
            "CanvasAuthoring", "Создать признак из элемента"
        ),
    )


def _learning(controller):
    owner = controller.main_window_logic
    return getattr(owner, "learning_workspace_coordinator", None) or getattr(
        owner, "learning_workspace", None
    )


def _import(controller, element_id, *, reassign=False):
    item = controller.elements_cache.get(element_id)
    if item is None or not require_geometry_source(controller, (item,)):
        return
    owner = _learning(controller)
    if owner is not None:
        (owner.reassign_pending_target if reassign else owner.import_frame)(element_id)


def add_pick_menu(menu, controller):
    pos = getattr(controller, "current_mouse_pos", None)
    if pos is None:
        return
    candidates = subjects_at_point(controller, pos)
    if len(candidates) < 2:
        return
    branch = add_owned_submenu(
        menu, QCoreApplication.translate("CanvasAuthoring", "Выбрать под курсором")
    )
    old_hover = (controller.hover_element_id, controller.hover_feature_id)
    kinds = {
        "element": QCoreApplication.translate("CanvasAuthoring", "Элемент"),
        "feature": QCoreApplication.translate("CanvasAuthoring", "Признак"),
        "edge": QCoreApplication.translate("CanvasAuthoring", "Связь"),
        "measurement": QCoreApplication.translate("CanvasAuthoring", "Измерение"),
    }
    for subject in candidates:
        action = branch.addAction(
            f"{kinds.get(subject.kind.value, '')} · {describe_subject(controller, subject)}"
        )
        def select_candidate(_checked=False, chosen=subject):
            select_subject(controller, chosen)
            controller._hover_pick_pin = (QPointF(pos), chosen)
            controller.update_view()

        action.triggered.connect(select_candidate)

        def preview(chosen=subject):
            controller.hover_element_id = (
                chosen.id if chosen.kind.value == "element" else None
            )
            controller.hover_feature_id = (
                chosen.id if chosen.kind.value == "feature" else None
            )
            controller.update_view()

        action.hovered.connect(preview)

    def restore():
        controller.hover_element_id, controller.hover_feature_id = old_hover
        controller.update_view()

    branch.aboutToHide.connect(restore)


def add_authoring_actions(menu, controller, subject, *, element_ids=(), feature_ids=()):
    from screen_selector.selector.ui.canvas.interaction.quick_tools import add_quick_tool_action

    add_quick_tool_action(menu, controller)
    if controller is None:
        return
    add_pick_menu(menu, controller)
    kind = subject.kind.value
    item = (
        controller.features_cache if kind == "feature" else controller.elements_cache
    ).get(subject.id)
    if item is None:
        return
    from screen_selector.selector.ui.authoring.frames.menu import add_frame_actions

    subjects = tuple(SelectionSubject.element(key) for key in element_ids) + tuple(
        SelectionSubject.feature(key) for key in feature_ids
    )
    add_frame_actions(menu, controller, subject, subjects=subjects)
    status = menu.addAction(visibility_explanation(controller, item, kind=kind))
    status.setEnabled(False)
    action = menu.addAction(
        QCoreApplication.translate(
            "CanvasAuthoring", "Открыть исходное изображение и показать элемент"
        )
    )
    action.triggered.connect(lambda: open_object_source(controller, item))
    from screen_selector.selector.ui.canvas.dataset_relation_actions import (
        create_dataset_relation,
    )
    from screen_selector.selector.application.dataset_area_policy import is_dataset_area

    if not is_dataset_area(item):
        action = menu.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Связать с будущей моделью датасета…"
            )
        )
        action.triggered.connect(lambda: create_dataset_relation(controller, subject))
    if kind == "feature":
        from screen_selector.selector.ui.authoring.frames.feature_commands import (
            add_feature_commands,
        )

        add_feature_commands(menu, controller, subject.id)
        return
    conversion = add_owned_submenu(
        menu, QCoreApplication.translate("CanvasAuthoring", "Создать на основе элемента")
    )
    action = conversion.addAction(
        QCoreApplication.translate("CanvasAuthoring", "Создать признак из элемента")
    )
    action.setToolTip(
        QCoreApplication.translate(
            "CanvasAuthoring",
            "Создаёт копию геометрии. Связи, изображения и результаты CV остаются у исходного элемента.",
        )
    )
    action.triggered.connect(
        lambda: create_feature_from_element(controller, subject.id)
    )
    action = conversion.addAction(
        QCoreApplication.translate(
            "CanvasAuthoring", "Создать контейнер вокруг элемента"
        )
    )
    action.setToolTip(
        QCoreApplication.translate(
            "CanvasAuthoring",
            "Создаёт отдельный контейнер. Исходный элемент, его изображения, связи и результаты сохраняются.",
        )
    )
    action.triggered.connect(lambda: _create_container(controller, subject))
    action = conversion.addAction(
        QCoreApplication.translate("CanvasAuthoring", "Импортировать элемент в датасет")
    )
    action.setEnabled(_learning(controller) is not None)
    action.setToolTip(
        QCoreApplication.translate(
            "CanvasAuthoring",
            "Создаёт разметку в выбранном датасете. Дальнейшие изменения рамки применяются к разметке отдельной командой.",
        )
    )
    action.triggered.connect(lambda: _import(controller, subject.id))
    properties = item.properties
    if properties.get("learning_handoff") and not properties.get(
        "learning_dataset_receipt"
    ):
        action = conversion.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Назначить текущий датасет и класс этого элемента"
            )
        )
        action.setEnabled(_learning(controller) is not None)
        action.triggered.connect(lambda: _import(controller, subject.id, reassign=True))
    receipt = getattr(controller.main_window_logic, "canvas_dataset_receipts", None)
    if receipt is not None and properties.get("learning_dataset_receipt"):
        from learning_workspace.canvas_dataset_receipt_menu import add_receipt_actions

        add_receipt_actions(menu, _learning(controller), controller, subject.id)
    adapter = getattr(controller.main_window_logic, "deferred_cv_binding", None)
    if adapter is not None and len(element_ids) > 1:
        menu.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Рассчитать CV выбранных областей последовательно"
            )
        ).triggered.connect(lambda: adapter.run_selected(element_ids))
        menu.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Отменить очередь расчётов CV"
            )
        ).triggered.connect(adapter.cancel_selected_runs)


def _create_container(controller, subject):
    item = controller.elements_cache.get(subject.id)
    if item is None or not require_geometry_source(controller, (item,)):
        return None
    return controller.create_structural_area_from_subjects((subject,))
