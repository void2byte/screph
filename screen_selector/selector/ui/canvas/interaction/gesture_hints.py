"""Feedforward text for the same policy that dispatches the next gesture."""

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, Qt

from screen_selector.selector.application.creation_tools import creation_spec_for_mode
from screen_selector.selector.ui.canvas.interaction.frames.picking import choose_at_point, subjects_at_point
from screen_selector.shared.enums import InteractionMode


@dataclass(frozen=True)
class CursorHintAction:
    key: str
    icon: str
    text: str
    shape: str = ""


@dataclass(frozen=True)
class CursorHint:
    action: str
    text: str
    shape: str = "rect"
    key: str = ""
    alternatives: tuple[CursorHintAction, ...] = ()


def _shortcut(controller, command, fallback):
    panel = getattr(controller.main_window_logic, "tools_panel", None)
    if panel is None:
        return fallback
    from screen_selector.selector.ui.tools.panel_components.shortcuts import command_display
    return command_display(panel, command)


def _hovered_relation(controller) -> str:
    """Relation under the pointer as already hit-tested by the hover pass."""
    from screen_selector.selector.ui.canvas.interaction.frames.picking import layer_selectable

    renderer = getattr(controller.view, "edge_renderer", None)
    edge_id = getattr(renderer, "hovered_mid_edge_id", None) or getattr(renderer, "hovered_edge_id", None)
    if not edge_id or edge_id not in controller.edges_map or not layer_selectable(controller, "annotations"):
        return ""
    return edge_id


def cursor_hint(controller):
    """Describe actual input priority, without changing selection or hit-test state."""
    policy = controller.interaction_policy
    mode = policy.effective_mode
    spec = creation_spec_for_mode(controller._universal_creation_mode or mode) or controller._universal_creation_spec
    from .universal_creation import creation_available

    can_create = creation_available(controller, spec)
    cancel = CursorHintAction("Esc", "cancel", QCoreApplication.translate("CanvasInteractionHints", "Отмена"))
    finish = CursorHintAction("Enter", "finish", QCoreApplication.translate("CanvasInteractionHints", "Готово"))
    if controller.edge_controller.relation_pending:
        text = (
            QCoreApplication.translate("CanvasInteractionHints", "Переместить конец связи: выберите область")
            if controller.edge_controller.repoint_request is not None
            else QCoreApplication.translate("CanvasInteractionHints", "Создать связь: выберите цель")
        )
        return CursorHint("relation", text, alternatives=(cancel,))
    if policy.pan_point is not None:
        return CursorHint("move", QCoreApplication.translate("CanvasInteractionHints", "Перемещение изображения"), alternatives=(cancel,))
    if mode == InteractionMode.NAVIGATE:
        edit_key = _shortcut(controller, "canvas.tool.select", "S")
        alternatives = (CursorHintAction(edit_key, "select", QCoreApplication.translate("CanvasInteractionHints", "Выбор и правка")),) if edit_key else ()
        return CursorHint("move", QCoreApplication.translate("CanvasInteractionHints", "Тянуть: переместить изображение"), alternatives=alternatives)
    drafts = any(child.region_draft is not None for child in (controller.element_controller, controller.feature_controller))
    if drafts:
        alternatives = [cancel]
        if policy.sticky or spec.shape in {"polygon", "magnetic_path"}:
            alternatives.insert(0, finish)
        return CursorHint("create", QCoreApplication.translate("CanvasInteractionHints", "Создание"), spec.shape, alternatives=tuple(alternatives))
    if controller._universal_resize_target is not None:
        return CursorHint("resize", QCoreApplication.translate("CanvasInteractionHints", "Изменить размер"), alternatives=(
            CursorHintAction("Shift", "proportions", QCoreApplication.translate("CanvasInteractionHints", "Пропорции")), cancel,
        ))
    if controller._selection_translation is not None:
        return CursorHint("move", QCoreApplication.translate("CanvasInteractionHints", "Перемещение"), alternatives=(
            CursorHintAction("Shift", "axis", QCoreApplication.translate("CanvasInteractionHints", "По оси")), cancel,
        ))
    if controller.object_marquee_active:
        return CursorHint("marquee", QCoreApplication.translate("CanvasInteractionHints", "Выбор рамкой"), alternatives=(cancel,))
    if policy.pending is not None:
        click_create = policy.pending[0] == "click_create"
        return CursorHint(
            "create" if click_create else "marquee",
            QCoreApplication.translate("CanvasInteractionHints", "Отпустить: создать · тянуть: править") if click_create else QCoreApplication.translate("CanvasInteractionHints", "Тянуть: выбрать рамкой"),
            spec.shape, alternatives=(cancel,),
        )
    if controller._selection_drag is not None:
        return CursorHint("move", QCoreApplication.translate("CanvasInteractionHints", "Перетащите для перемещения"), alternatives=(cancel,))

    candidates = subjects_at_point(controller, controller.current_mouse_pos, objects_only=True)
    subject = choose_at_point(
        controller, controller.current_mouse_pos, objects_only=True,
        cycle=True, remember=False, candidates=candidates,
    )
    target = controller._universal_resize_hover
    over_frame = subject is not None or target is not None
    override = policy.override()
    if policy.create_over:
        return CursorHint(
            "create" if can_create else "blocked",
            QCoreApplication.translate("CanvasInteractionHints", "Создать поверх") if can_create else QCoreApplication.translate("CanvasInteractionHints", "Создание недоступно"),
            spec.shape, key="C" if override == "create" else "",
        )
    if creation_spec_for_mode(mode) is not None:
        edit_key = _shortcut(controller, "canvas.tool.select", "")
        if edit_key:
            return CursorHint("create" if can_create else "blocked", QCoreApplication.translate("CanvasInteractionHints", "Создать") if can_create else QCoreApplication.translate("CanvasInteractionHints", "Создание недоступно"), spec.shape, alternatives=(
                CursorHintAction(edit_key, "select", QCoreApplication.translate("CanvasInteractionHints", "Выбор и правка")),
            ))
        return None
    if mode not in {InteractionMode.UNIVERSAL, InteractionMode.SELECT, InteractionMode.MOVE, InteractionMode.RESIZE}:
        return None
    modifiers = policy.modifiers
    if policy.routed_modifiers() == Qt.KeyboardModifier.ShiftModifier and mode in {InteractionMode.SELECT, InteractionMode.UNIVERSAL}:
        held = ("Ctrl+Shift" if modifiers & Qt.KeyboardModifier.ShiftModifier else "Ctrl") if modifiers & Qt.KeyboardModifier.ControlModifier else "Shift"
        return CursorHint("marquee", QCoreApplication.translate("CanvasInteractionHints", "Клик: добавить · тянуть: выбрать"), key=held)
    if modifiers & Qt.KeyboardModifier.ControlModifier and not override:
        return CursorHint("select", QCoreApplication.translate("CanvasInteractionHints", "Добавить / убрать из набора"), key="Ctrl") if over_frame else None
    if not over_frame:
        if mode in {InteractionMode.UNIVERSAL, InteractionMode.SELECT} and _hovered_relation(controller):
            # An existing relation offers selection and editing, not creation.
            return CursorHint("select", QCoreApplication.translate("CanvasInteractionHints", "Клик: выбрать связь"), alternatives=(
                CursorHintAction(
                    QCoreApplication.translate("CanvasInteractionHints", "ПКМ"),
                    "relation",
                    QCoreApplication.translate("CanvasInteractionHints", "Изменить или переместить связь"),
                ),
            ))
        return None

    alternatives = []
    if policy.click_create and controller.mode == InteractionMode.UNIVERSAL and modifiers == Qt.KeyboardModifier.NoModifier:
        action = "create" if can_create else "blocked"
        text = QCoreApplication.translate("CanvasInteractionHints", "Клик: создать") if can_create else QCoreApplication.translate("CanvasInteractionHints", "Создание недоступно · тянуть: правка")
        alternatives.extend((
            CursorHintAction(QCoreApplication.translate("CanvasInteractionHints", "Тянуть"), "resize" if target else "move", QCoreApplication.translate("CanvasInteractionHints", "Правка")),
            CursorHintAction("Alt", "select", QCoreApplication.translate("CanvasInteractionHints", "Выбрать")),
        ))
    else:
        action = "resize" if target is not None else "move"
        text = QCoreApplication.translate("CanvasInteractionHints", "Изменить размер") if target is not None else QCoreApplication.translate("CanvasInteractionHints", "Клик: выбрать · тянуть: двигать")
        requires_region = target is not None or mode == InteractionMode.RESIZE
        if subject is not None and controller.frame_document.availability(
            (subject,), geometry=requires_region
        ) is not None:
            action, text = "select", QCoreApplication.translate("CanvasInteractionHints", "Выбрать · правка недоступна")
        if can_create and not override:
            alternatives.append(CursorHintAction("C", "create", QCoreApplication.translate("CanvasInteractionHints", "Создать")))
        if mode in {InteractionMode.UNIVERSAL, InteractionMode.SELECT}:
            alternatives.append(CursorHintAction("Shift", "marquee", QCoreApplication.translate("CanvasInteractionHints", "Выделить")))
    count = len(candidates)
    if count > 1 and not policy.busy():
        alternatives.append(CursorHintAction("[ / ]", "cycle", QCoreApplication.translate("CanvasInteractionHints", "Цель {count}").format(count=count)))
    return CursorHint(action, text, spec.shape, alternatives=tuple(alternatives))
