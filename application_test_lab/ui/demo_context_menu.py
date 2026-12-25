"""Finite contextual presentation commands for the live authoring session."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QMenu
from screph_character.action_catalog import ACTION_CATALOG, TARGET_ACTIONS
from .demo_character_actions import action_label


class DemoContextMenu(QMenu):
    def __init__(self, session, widget, *, character=False):
        super().__init__(session.host)
        self.setObjectName("demoCharacterMenu" if character else "demoElementMenu")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if character:
            groups = {"greeting": self.tr("Приветствие"), "explanation": self.tr("Объяснение"),
                      "work": self.tr("Работа и ожидание"), "reaction": self.tr("Реакции"), "humor": self.tr("Короткие сценки")}
            for group, label in groups.items():
                menu = self.addMenu(label)
                for definition in ACTION_CATALOG:
                    if definition.group != group or definition.name in TARGET_ACTIONS:
                        continue
                    name = definition.name
                    action = menu.addAction(action_label(name))
                    action.setObjectName("demoCharacterAction_" + name)
                    action.triggered.connect(lambda _checked=False, name=name: session.invoke(session.context_character_action, name))
            self.addSeparator()
            self.addAction(self.tr("Перетащить персонажа"), lambda: session.invoke(session.begin_character_drag))
            self.addAction(self.tr("Автодвижение персонажа"), lambda: session.invoke(session.release_character))
        else:
            action = self.addAction(self.tr("Указать и подсветить"))
            action.setObjectName("demoElementFocus")
            action.triggered.connect(lambda: session.invoke(session.context_focus, widget))
            if isinstance(widget, QAbstractButton) and widget.isEnabled():
                action = self.addAction(self.tr("Отметить нажатие курсором"))
                action.setObjectName("demoElementPress")
                action.triggered.connect(lambda: session.invoke(session.context_focus, widget, press=True))
            self.addSeparator()
            for scale in (1.5, 2., 3.):
                action = self.addAction(self.tr("Увеличить ×{scale}").format(scale=scale))
                action.setObjectName("demoElementZoom" + str(scale))
                action.triggered.connect(lambda _checked=False, scale=scale: session.invoke(session.context_zoom, widget, scale))
            if session.actor is not None:
                menu = self.addMenu(self.tr("Жест персонажа к элементу"))
                for definition in ACTION_CATALOG:
                    if definition.name not in TARGET_ACTIONS:
                        continue
                    name = definition.name
                    action = menu.addAction(action_label(name))
                    action.setObjectName("demoCharacterAction_" + name)
                    action.triggered.connect(lambda _checked=False, name=name: session.invoke(session.context_character_action, name, widget))
                action = self.addAction(self.tr("Скреп возьмёт и поднесёт элемент"))
                action.setObjectName("demoElementCharacterZoom")
                action.triggered.connect(lambda: session.invoke(session.context_zoom, widget, 2.))
            if session.zoom is not None and session.zoom.busy:
                self.addAction(self.tr("Вернуть элемент"), lambda: session.invoke(session.restore_zoom))
