"""Selection Area controls; commands and basket membership belong to the controller."""

from PySide6.QtCore import QCoreApplication, QEvent, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QSizePolicy, QWidget


class SelectionAreaActionsWidget(QWidget):
    refresh_requested = Signal()
    attach_requested = Signal()
    attach_all_requested = Signal()
    detach_requested = Signal()
    membership_lock_requested = Signal()
    convert_to_element_requested = Signal()
    create_around_requested = Signal()
    convert_from_element_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(6)
        self.semantics_label = QLabel(self)
        self.semantics_label.setWordWrap(True)
        layout.addWidget(self.semantics_label, 0, 0, 1, 2)
        self.refresh_button = QPushButton(self)
        self.attach_button = QPushButton(self)
        self.attach_all_button = QPushButton(self)
        self.detach_button = QPushButton(self)
        self.membership_lock_button = QPushButton(self)
        self.convert_to_element_button = QPushButton(self)
        self.create_around_button = QPushButton(self)
        self.convert_from_element_button = QPushButton(self)
        for button, signal, row, column in (
            (self.refresh_button, self.refresh_requested, 1, 0),
            (self.membership_lock_button, self.membership_lock_requested, 1, 1),
            (self.attach_button, self.attach_requested, 2, 0),
            (self.detach_button, self.detach_requested, 2, 1),
            (self.attach_all_button, self.attach_all_requested, 3, 0),
            (self.convert_to_element_button, self.convert_to_element_requested, 3, 1),
            (self.create_around_button, self.create_around_requested, 4, 0),
            (self.convert_from_element_button, self.convert_from_element_requested, 4, 1),
        ):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            button.clicked.connect(signal)
            layout.addWidget(button, row, column)
        for column in range(2):
            layout.setColumnStretch(column, 1)
        self.retranslate_ui()
        self.set_selection(selected=False, is_area=False)

    def set_selection(self, *, selected: bool, is_area: bool) -> None:
        self.setVisible(selected)
        area_selected = selected and is_area
        self.semantics_label.setVisible(area_selected)
        for button in (
            self.refresh_button, self.attach_button, self.attach_all_button,
            self.detach_button, self.membership_lock_button, self.convert_to_element_button,
        ):
            button.setVisible(area_selected)
            button.setEnabled(area_selected)
        for button in (self.create_around_button, self.convert_from_element_button):
            button.setVisible(selected and not is_area)
            button.setEnabled(selected and not is_area)

    def retranslate_ui(self) -> None:
        self.semantics_label.setText(QCoreApplication.translate("MainInfoPanelView", "Структурная область: элементы получают родителя, а признаки — владельца."))
        for button, text in (
            (self.refresh_button, QCoreApplication.translate("MainInfoPanelView", "Обновить состав")),
            (self.attach_button, QCoreApplication.translate("MainInfoPanelView", "Привязать...")),
            (self.attach_all_button, QCoreApplication.translate("MainInfoPanelView", "Привязать все")),
            (self.detach_button, QCoreApplication.translate("MainInfoPanelView", "Отвязать...")),
            (self.membership_lock_button, QCoreApplication.translate("MainInfoPanelView", "Блокировка...")),
            (self.convert_to_element_button, QCoreApplication.translate("MainInfoPanelView", "В обычный")),
            (self.create_around_button, QCoreApplication.translate("MainInfoPanelView", "Область вокруг")),
            (self.convert_from_element_button, QCoreApplication.translate("MainInfoPanelView", "Сделать областью")),
        ):
            button.setText(text)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class SelectionAreaBasketWidget(QWidget):
    add_requested = Signal()
    create_requested = Signal()
    clear_requested = Signal()

    def __init__(self, object_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._element_count = 0
        self._feature_count = 0
        self._current_subject_in_basket = False
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(6)
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label, 0, 0, 1, 3)
        self.add_button = QPushButton(self)
        self.create_button = QPushButton(self)
        self.clear_button = QPushButton(self)
        for column, (button, signal) in enumerate((
            (self.add_button, self.add_requested),
            (self.create_button, self.create_requested),
            (self.clear_button, self.clear_requested),
        )):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            button.clicked.connect(signal)
            layout.addWidget(button, 1, column)
            layout.setColumnStretch(column, 1)
        self.set_state(element_count=0, feature_count=0, current_subject_available=False)
        self.hide()

    def set_state(
        self, *, element_count: int, feature_count: int,
        current_subject_available: bool, current_subject_in_basket: bool = False,
    ) -> None:
        self._element_count = max(0, int(element_count or 0))
        self._feature_count = max(0, int(feature_count or 0))
        self._current_subject_in_basket = bool(current_subject_in_basket)
        self.add_button.setEnabled(current_subject_available and not self._current_subject_in_basket)
        has_items = self._element_count + self._feature_count > 0
        self.create_button.setEnabled(has_items)
        self.clear_button.setEnabled(has_items)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.summary_label.setText(QCoreApplication.translate(
            "MainInfoPanelView", "Набор области: элементов={elements}, признаков={features}"
        ).format(elements=self._element_count, features=self._feature_count))
        self.add_button.setText(
            QCoreApplication.translate("MainInfoPanelView", "Уже в наборе")
            if self._current_subject_in_basket else
            QCoreApplication.translate("MainInfoPanelView", "В набор")
        )
        self.create_button.setText(QCoreApplication.translate("MainInfoPanelView", "Создать из набора"))
        self.clear_button.setText(QCoreApplication.translate("MainInfoPanelView", "Очистить"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
