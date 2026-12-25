"""One command catalog and availability projection for frame context menus."""

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.ui.context_menu import add_owned_submenu
from screen_selector.selector.ui.authoring.frames.attention import (
    isolate,
    isolate_attention,
    next_attention,
)
from screen_selector.selector.ui.authoring.frames.clipboard import (
    copy_frames,
    pointer_anchor,
)
from screen_selector.selector.ui.authoring.frames.clipboard_dialog import (
    duplicate_frames,
    paste_at,
    paste_dialog,
)
from screen_selector.selector.ui.authoring.frames.context import (
    edit_reason,
    guarded_action,
    selected_frames,
)
from screen_selector.selector.ui.authoring.frames.geometry import arrange
from screen_selector.selector.ui.authoring.frames.geometry_dialog import edit_geometry


@dataclass(frozen=True)
class FrameCommand:
    id: str
    title: str
    invoke: Callable
    reason: str = ""


def add_command(menu, command):
    action = menu.addAction(command.title)
    shortcut = {
        "geometry": "Alt+Enter",
        "duplicate": "Ctrl+D",
        "copy": "Ctrl+C",
        "paste_here": "Ctrl+V",
        "next_attention": "F7",
    }.get(command.id)
    if shortcut:
        action.setText(command.title + "\t" + shortcut)
    action.setObjectName("frameAction_" + command.id)
    action.setEnabled(not command.reason)
    action.setToolTip(command.reason or command.title)
    action.setStatusTip(command.reason or command.title)
    action.triggered.connect(lambda _checked=False: command.invoke())
    return action


def frame_commands(controller, subjects):
    reason = edit_reason(controller, subjects)
    # Menus are built where the user clicked; "Paste here" keeps that point.
    anchor = pointer_anchor(controller)
    no_clipboard = (
        ""
        if controller.frame_action_state.clipboard
        else QCoreApplication.translate("FrameActions", "Сначала скопируйте рамки")
    )

    def guarded(callback):
        return guarded_action(controller, subjects, callback)

    return (
        FrameCommand(
            "geometry",
            QCoreApplication.translate("FrameActions", "Геометрия…"),
            guarded(lambda: edit_geometry(controller, subjects)),
            reason,
        ),
        FrameCommand(
            "duplicate",
            QCoreApplication.translate("FrameActions", "Дублировать области…"),
            guarded(lambda: duplicate_frames(controller, subjects)),
            reason,
        ),
        FrameCommand(
            "copy",
            QCoreApplication.translate(
                "FrameActions", "Скопировать рамки для другого изображения"
            ),
            guarded(lambda: copy_frames(controller, subjects)),
            reason,
        ),
        FrameCommand(
            "paste_here",
            QCoreApplication.translate("FrameActions", "Вставить рамки здесь"),
            guarded(lambda: paste_at(controller, anchor)),
            no_clipboard,
        ),
        FrameCommand(
            "paste",
            QCoreApplication.translate("FrameActions", "Вставить рамки…"),
            guarded(lambda: paste_dialog(controller)),
            no_clipboard,
        ),
        FrameCommand(
            "isolate",
            QCoreApplication.translate("FrameActions", "Показать только выбранные"),
            lambda: isolate(controller, subjects),
        ),
        FrameCommand(
            "isolate_related",
            QCoreApplication.translate(
                "FrameActions", "Показать выбранные и связанные"
            ),
            lambda: isolate(controller, subjects, related=True),
        ),
        FrameCommand(
            "restore_visibility",
            QCoreApplication.translate("FrameActions", "Завершить изоляцию"),
            lambda: isolate(controller, ()),
            (
                ""
                if controller.frame_action_state.isolated
                else QCoreApplication.translate("FrameActions", "Изоляция не включена")
            ),
        ),
        FrameCommand(
            "next_attention",
            QCoreApplication.translate(
                "FrameActions", "Следующая область, требующая внимания"
            ),
            lambda: next_attention(controller),
        ),
        FrameCommand(
            "attention",
            QCoreApplication.translate(
                "FrameActions", "Показать области, требующие внимания"
            ),
            lambda: isolate_attention(controller),
        ),
    )


def add_frame_actions(menu, controller, subject, *, subjects=()):
    subjects = selected_frames(controller, subject, subjects)
    if not subjects:
        return
    menu.setToolTipsVisible(True)
    branch = add_owned_submenu(
        menu,
        QCoreApplication.translate(
            "FrameActions", "Действия с областями ({count})"
        ).format(count=len(subjects)),
    )
    branch.setToolTipsVisible(True)
    for command in frame_commands(controller, subjects):
        add_command(branch, command)
    arrange_menu = add_owned_submenu(
        branch,
        QCoreApplication.translate("FrameActions", "Выровнять и изменить размеры"),
    )
    labels = (
        ("left", QCoreApplication.translate("FrameActions", "По левому краю")),
        ("right", QCoreApplication.translate("FrameActions", "По правому краю")),
        ("top", QCoreApplication.translate("FrameActions", "По верхнему краю")),
        ("bottom", QCoreApplication.translate("FrameActions", "По нижнему краю")),
        (
            "center_x",
            QCoreApplication.translate("FrameActions", "Центры по горизонтали"),
        ),
        ("center_y", QCoreApplication.translate("FrameActions", "Центры по вертикали")),
        ("width", QCoreApplication.translate("FrameActions", "Одинаковая ширина")),
        ("height", QCoreApplication.translate("FrameActions", "Одинаковая высота")),
        ("size", QCoreApplication.translate("FrameActions", "Одинаковый размер")),
        (
            "distribute_x",
            QCoreApplication.translate(
                "FrameActions", "Равные интервалы по горизонтали"
            ),
        ),
        (
            "distribute_y",
            QCoreApplication.translate("FrameActions", "Равные интервалы по вертикали"),
        ),
    )
    for operation, title in labels:
        minimum = 3 if operation.startswith("distribute_") else 2
        reason = edit_reason(controller, subjects) or (
            QCoreApplication.translate(
                "FrameActions", "Выберите не менее {count} областей"
            ).format(count=minimum)
            if len(subjects) < minimum
            else ""
        )
        add_command(
            arrange_menu,
            FrameCommand(
                operation,
                title,
                guarded_action(
                    controller,
                    subjects,
                    lambda op=operation: arrange(controller, subjects, op),
                ),
                reason,
            ),
        )
    hint = arrange_menu.addAction(
        QCoreApplication.translate(
            "FrameActions", "Образец — активная область в наборе"
        )
    )
    hint.setEnabled(False)
    from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
        frame_geometry,
    )
    from screen_selector.selector.ui.authoring.frames.context import item_for
    from screen_selector.selector.ui.authoring.frames.contour import edit_vertex

    geometry = frame_geometry(item_for(controller, subject))
    if len(subjects) == 1 and geometry is not None and geometry.points:
        contour = add_owned_submenu(
            branch, QCoreApplication.translate("FrameActions", "Редактировать контур")
        )
        for operation, title in (
            ("next", QCoreApplication.translate("FrameActions", "Следующая вершина")),
            (
                "insert",
                QCoreApplication.translate(
                    "FrameActions", "Добавить вершину у курсора"
                ),
            ),
            (
                "delete",
                QCoreApplication.translate("FrameActions", "Удалить активную вершину"),
            ),
        ):
            add_command(
                contour,
                FrameCommand(
                    "vertex_" + operation,
                    title,
                    guarded_action(
                        controller,
                        subjects,
                        lambda op=operation: edit_vertex(controller, subject, op),
                    ),
                    edit_reason(controller, subjects),
                ),
            )
    branch.addSeparator()
    from screen_selector.selector.ui.authoring.frames.visibility import set_visible

    for visible, title in (
        (
            False,
            QCoreApplication.translate(
                "FrameActions", "Скрыть выбранные рамки (без содержимого)"
            ),
        ),
        (
            True,
            QCoreApplication.translate(
                "FrameActions", "Показать выбранные рамки (без содержимого)"
            ),
        ),
    ):
        add_command(
            branch,
            FrameCommand(
                "show" if visible else "hide",
                title,
                guarded_action(
                    controller,
                    subjects,
                    lambda state=visible: set_visible(controller, subjects, state),
                ),
            ),
        )
    for key, title in (
        (
            "snap",
            QCoreApplication.translate(
                "FrameActions", "Привязка к границам изображения и областей"
            ),
        ),
        (
            "keep_proportions",
            QCoreApplication.translate("FrameActions", "Сохранять пропорции"),
        ),
    ):
        action = branch.addAction(title)
        action.setObjectName("frameAction_" + key)
        action.setCheckable(True)
        action.setChecked(getattr(controller.frame_action_state, key))
        action.toggled.connect(
            lambda checked, name=key: setattr(
                controller.frame_action_state, name, checked
            )
        )
    from screen_selector.selector.ui.authoring.frames.relations import begin_chain

    action = branch.addAction(
        QCoreApplication.translate("FrameActions", "Связать с несколькими областями…")
    )
    action.setObjectName("frameAction_relation_chain")
    action.setEnabled(not controller.is_object_locked(subject.kind.value, subject.id))
    action.triggered.connect(
        guarded_action(controller, (subject,), lambda: begin_chain(controller, subject))
    )
    owner = getattr(controller.main_window_logic, "learning_workspace", None)
    if owner is not None:
        from learning_workspace.canvas_frame_batch import add_batch_actions

        add_batch_actions(branch, owner, controller, subjects)


def add_background_actions(menu, controller):
    for command in frame_commands(controller, ()):
        if command.id in {
            "paste_here", "paste", "restore_visibility", "next_attention", "attention",
        }:
            add_command(menu, command)
