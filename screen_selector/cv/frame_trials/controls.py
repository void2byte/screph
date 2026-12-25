"""Named frame-testing mode and its options in the processing header."""
from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget
from ui_common.assets import load_icon


class FrameTrialControls(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.pin = QToolButton(self)
        self.pin.setObjectName("cvFrameTrialPin")
        self.pin.setCheckable(True)
        self.pin.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.pin.setAutoRaise(False)
        self.settings = QToolButton(self)
        self.settings.setObjectName("cvFrameTrialSettings")
        self.settings.setIcon(load_icon("settings.svg"))
        self.settings.setAutoRaise(True)
        layout.addWidget(self.pin)
        layout.addWidget(self.settings)
        self.pin.toggled.connect(self._pin)
        self.settings.clicked.connect(self._settings)
        self.retranslate_ui()

    def bind(self, owner):
        owner.changed.connect(self.refresh)
        self.refresh()

    def _pin(self, checked):
        owner = self.panel.frame_trials
        try:
            owner.set_pinned(checked)
        except (ValueError, RuntimeError, OSError) as exc:
            self.panel.metrics_label.setText(str(exc))
        self.refresh()

    def refresh(self):
        owner = getattr(self.panel, "frame_trials", None)
        with QSignalBlocker(self.pin):
            self.pin.setChecked(bool(owner and owner.pinned))

    def _settings(self):
        from .menu import add_actions
        owner = self.panel.frame_trials
        menu = QMenu(self)
        automatic = menu.addAction(self.tr("Пересчитывать при смене изображения и настройке"))
        automatic.setObjectName("cvTrialAutomatic")
        automatic.setCheckable(True)
        automatic.setChecked(owner.pin_session.automatic)
        compare = menu.addAction(self.tr("Расширенный просмотр на Canvas"))
        compare.setObjectName("cvTrialCanvasComparison")
        compare.setCheckable(True)
        compare.setChecked(owner.comparison.enabled)
        compare.setEnabled(owner.viewing)
        reference = menu.addAction(self.tr("Оставить текущий результат для сравнения"))
        reference.setObjectName("cvTrialRetainReference")
        reference.setEnabled(owner.selected_result is not None)
        scope_menu = menu.addMenu(self.tr("При изменении общей обработки пересчитывать"))
        group = QActionGroup(menu)
        scopes = {}
        for key, label in (("current", self.tr("Текущее изображение")),
                           ("selected", self.tr("Выбранные кадры таймлайна")),
                           ("all", self.tr("Весь таймлайн"))):
            action = scope_menu.addAction(label)
            action.setObjectName("cvTrialAutoScope_" + key)
            action.setCheckable(True)
            action.setChecked(owner.pin_session.auto_scope == key)
            group.addAction(action)
            scopes[action] = key
        menu.addSeparator()
        actions = add_actions(menu, owner)
        try:
            selected = menu.exec(self.settings.mapToGlobal(self.settings.rect().bottomLeft()))
            if selected is automatic:
                owner.pin_session.automatic = automatic.isChecked()
                if owner.pinned and automatic.isChecked():
                    owner.pin_session.refresh()
            elif selected in scopes:
                owner.pin_session.auto_scope = scopes[selected]
            elif selected is compare:
                owner.comparison.set_enabled(compare.isChecked())
            elif selected is reference:
                owner.comparison.retain_current()
            elif selected in actions:
                owner.invoke(actions[selected])
        except (ValueError, RuntimeError, OSError) as exc:
            self.panel.metrics_label.setText(str(exc))
        finally:
            menu.deleteLater()

    def retranslate_ui(self):
        text = self.tr("Проверка на кадрах")
        self.pin.setText(text)
        self.pin.setAccessibleName(text)
        self.pin.setToolTip(text + "\n" + self.tr("Общая схема для разных изображений. Положение рамки запоминается отдельно для каждого изображения.")
                            + "\n" + self.tr("Выбор другой рамки выключает проверку. Для продолжения выберите исходную рамку и снова нажмите эту кнопку.")
                            + "\n" + self.tr("Перемещайте рамку и её углы. Shift + перетаскивание задаёт новую область; Esc отменяет жест."))
        text = self.tr("Настройки проверки обработки на изображениях")
        self.settings.setAccessibleName(text)
        self.settings.setToolTip(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in {QEvent.Type.LanguageChange, QEvent.Type.PaletteChange}:
            self.retranslate_ui()
