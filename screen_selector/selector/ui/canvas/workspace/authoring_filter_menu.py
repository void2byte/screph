"""Small dynamic filter menu; values project the current Canvas owners."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QActionGroup

from screen_selector.selector.ui.context_menu import add_owned_submenu
from screen_selector.selector.ui.canvas.interaction.visibility import (
    ObjectFilter,
    set_filter,
)


def add_authoring_filter_menu(menu, controller):
    submenu = add_owned_submenu(
        menu, QCoreApplication.translate("CanvasAuthoring", "Фильтры областей")
    )

    def fill():
        submenu.clear()
        submenu._owned_submenus = []
        policy = getattr(controller, "object_filter", ObjectFilter())
        values = {"dataset_id": {}, "class_id": {}}
        for element in controller.elements_cache.values():
            for key, property_name, name_key in (
                ("dataset_id", "learning_dataset", "name"),
                ("class_id", "learning_annotation", "class_name"),
            ):
                record = element.properties.get(property_name, {})
                identifier = str(record.get(key) or "")
                if identifier:
                    values[key][identifier] = str(record.get(name_key) or identifier)
        choices = [
            (
                "role",
                QCoreApplication.translate("CanvasAuthoring", "Назначение"),
                {
                    "element": QCoreApplication.translate(
                        "CanvasAuthoring", "Элементы"
                    ),
                    "container": QCoreApplication.translate(
                        "CanvasAuthoring", "Контейнеры"
                    ),
                    "dataset": QCoreApplication.translate(
                        "CanvasAuthoring", "Датасеты"
                    ),
                    "feature": QCoreApplication.translate(
                        "CanvasAuthoring", "Признаки"
                    ),
                },
            ),
            (
                "dataset_id",
                QCoreApplication.translate("CanvasAuthoring", "Датасет"),
                values["dataset_id"],
            ),
            (
                "class_id",
                QCoreApplication.translate("CanvasAuthoring", "Класс"),
                values["class_id"],
            ),
            (
                "cv_state",
                QCoreApplication.translate("CanvasAuthoring", "Состояние CV"),
                dict(
                    zip(
                        ("assigned", "pending", "running", "ready", "stale", "error"),
                        (
                            QCoreApplication.translate("CanvasAuthoring", "Назначен"),
                            QCoreApplication.translate(
                                "CanvasAuthoring", "Ожидает запуска"
                            ),
                            QCoreApplication.translate(
                                "CanvasAuthoring", "Вычисляется"
                            ),
                            QCoreApplication.translate(
                                "CanvasAuthoring", "Результат готов"
                            ),
                            QCoreApplication.translate("CanvasAuthoring", "Устарел"),
                            QCoreApplication.translate("CanvasAuthoring", "Ошибка"),
                        ),
                    )
                ),
            ),
        ]
        for field, title, options in choices:
            branch = add_owned_submenu(submenu, title)
            group = QActionGroup(branch)
            for value, label in {
                "": QCoreApplication.translate("CanvasAuthoring", "Все"),
                **options,
            }.items():
                action = branch.addAction(label)
                action.setCheckable(True)
                action.setChecked(getattr(policy, field) == value)
                group.addAction(action)
                action.triggered.connect(
                    lambda checked=False, key=field, val=value: set_filter(
                        controller, **{key: val}
                    )
                )
        submenu.addAction(
            QCoreApplication.translate("CanvasAuthoring", "Сбросить фильтры")
        ).triggered.connect(
            lambda: set_filter(
                controller, role="", dataset_id="", class_id="", cv_state=""
            )
        )

    submenu.aboutToShow.connect(fill)
    menu.addSeparator()
    for attribute, label in (
        (
            "select_region_outlines",
            QCoreApplication.translate(
                "CanvasAuthoring", "Выбирать области по контуру"
            ),
        ),
        (
            "move_selection_contents",
            QCoreApplication.translate(
                "CanvasAuthoring", "Перемещать содержимое и зависимые признаки"
            ),
        ),
    ):
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(bool(getattr(controller, attribute, False)))
        action.toggled.connect(
            lambda checked, key=attribute: setattr(controller, key, checked)
        )
    return submenu
