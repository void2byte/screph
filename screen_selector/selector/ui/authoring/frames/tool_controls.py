"""Project the existing frame commands into the universal tool's options menu."""

from PySide6.QtCore import QCoreApplication
from screen_selector.selector.ui.authoring.frames.context import (
    selected_frames, guarded_action, edit_reason, item_for,
)
from screen_selector.selector.ui.authoring.frames.contour import (
    contour_editing_active, set_contour_editing,
)
from screen_selector.selector.ui.authoring.frames.menu import (
    add_command, add_frame_actions, frame_commands,
)
from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_geometry


class CanvasToolOptionsAdapter:
    def __init__(self, window):
        self.window = window

    def populate(self, menu):
        controller = self.window.canvas_controller
        create_over = menu.addAction(QCoreApplication.translate(
            "ToolsPanel", "Следующий жест: создать поверх"
        ))
        create_over.setObjectName("UniversalCreateOver")
        create_over.setCheckable(True)
        create_over.setChecked(controller._universal_create_over)
        create_over.setToolTip(QCoreApplication.translate(
            "ToolsPanel", "Следующее нажатие на Canvas начнёт создание выбранной формы "
            "даже внутри существующей рамки. Esc отменяет ожидание."
        ))
        create_over.triggered.connect(
            lambda checked: controller.set_universal_create_over(checked)
        )
        menu.addSeparator()
        subjects = selected_frames(controller)
        active = controller.selection_subject
        title = menu.addAction(QCoreApplication.translate(
            "ToolsPanel", "Выбрано объектов: {count}"
        ).format(count=len(subjects)))
        title.setEnabled(False)
        # Reuse availability, stale-context guards, preview and Undo, including
        # the existing numeric multi-object geometry editor.
        command = next(c for c in frame_commands(controller, subjects) if c.id == "geometry")
        add_command(menu, command)
        geometry = frame_geometry(item_for(controller, active)) if active in subjects else None
        contour = menu.addAction(QCoreApplication.translate("ToolsPanel", "Редактировать вершины"))
        contour.setObjectName("UniversalEditVertices")
        contour.setCheckable(True)
        contour.setChecked(bool(geometry is not None and geometry.points and contour_editing_active(controller)))
        contour.setEnabled(bool(len(subjects) == 1 and geometry is not None and geometry.points and not edit_reason(controller, subjects)))
        contour.setToolTip(QCoreApplication.translate(
            "ToolsPanel", "Вершины: Tab — следующая, Enter — добавить, Delete — удалить; "
            "стрелки — сдвинуть. Двойной клик правит контур вместо создания связи."
        ))
        contour.triggered.connect(guarded_action(
            controller, subjects, lambda: self.set_contour(active, contour.isChecked())
        ))
        for key, title in (
            ("snap", QCoreApplication.translate("ToolsPanel", "Привязка к границам")),
            ("keep_proportions", QCoreApplication.translate("ToolsPanel", "Сохранять пропорции")),
        ):
            action = menu.addAction(title)
            action.setObjectName("UniversalOption_" + key)
            action.setCheckable(True)
            action.setChecked(getattr(controller.frame_action_state, key))
            action.triggered.connect(guarded_action(
                controller, subjects,
                lambda name=key, control=action: self.set_option(name, control.isChecked()),
            ))
        relation = menu.addAction(QCoreApplication.translate("ToolsPanel", "Начать связь от выбранного объекта…"))
        relation.setObjectName("UniversalBeginRelation")
        relation.setEnabled(active in subjects and not controller.is_object_locked(active.kind, active.id))
        relation.triggered.connect(guarded_action(controller, subjects, lambda: self._begin_relation(active)))
        if subjects:
            add_frame_actions(menu, controller, active, subjects=subjects)

    def set_contour(self, subject, enabled):
        if not self.window.tools_panel.activate_mode("universal"):
            return False
        return set_contour_editing(self.window.canvas_controller, subject, enabled)

    def set_option(self, key, checked):
        controller = self.window.canvas_controller
        if controller.can_switch_tool():
            setattr(controller.frame_action_state, key, bool(checked))
            controller.update_view()

    def _begin_relation(self, subject):
        panel = self.window.tools_panel
        controller = self.window.canvas_controller
        if not panel.activate_mode("universal"):
            return
        if controller.finalize_pending_geometry_edit(trigger="universal_relation"):
            controller.edge_controller.begin_relation(subject, persistent=True)
            controller.update_view()
