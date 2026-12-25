"""Native draft editor for the timeline owner's named track layouts."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                              QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                              QPushButton, QVBoxLayout)


class TimelineTrackPreferences(QDialog):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("timelineTrackPreferences")
        self.resize(420, 430)
        layout = QVBoxLayout(self)
        self.help_label = QLabel(self)
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)
        self.tracks = QListWidget(self)
        self.tracks.setObjectName("timelineTrackVisibility")
        self.tracks.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        layout.addWidget(self.tracks)
        order_buttons = QHBoxLayout()
        self.up = QPushButton(self)
        self.down = QPushButton(self)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        order_buttons.addWidget(self.up)
        order_buttons.addWidget(self.down)
        order_buttons.addStretch()
        layout.addLayout(order_buttons)
        profile_row = QHBoxLayout()
        self.profile = QComboBox(self)
        self.profile.setObjectName("timelineSavedTrackProfile")
        self.apply_profile = QPushButton(self)
        self.delete_profile = QPushButton(self)
        self.apply_profile.clicked.connect(self._apply_profile)
        self.delete_profile.clicked.connect(self._delete_profile)
        profile_row.addWidget(self.profile, 1)
        profile_row.addWidget(self.apply_profile)
        profile_row.addWidget(self.delete_profile)
        layout.addLayout(profile_row)
        save_row = QHBoxLayout()
        self.profile_name = QLineEdit(self)
        self.profile_name.setObjectName("timelineTrackProfileName")
        self.profile_name.setMaxLength(80)
        self.save_profile = QPushButton(self)
        self.save_profile.clicked.connect(self._save_profile)
        self.profile_name.textChanged.connect(lambda text: self.save_profile.setEnabled(bool(text.strip())))
        save_row.addWidget(self.profile_name, 1)
        save_row.addWidget(self.save_profile)
        layout.addLayout(save_row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply_layout)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.retranslate_ui()
        self._load_layout()
        self._load_profiles()
        self.save_profile.setEnabled(False)

    def _load_layout(self):
        settings = self.controller.settings
        descriptors = self.controller.track_descriptors()
        titles = {descriptor.track_id: descriptor.title for descriptor in descriptors}
        ids = list(dict.fromkeys([*settings.track_order, *titles, *settings.hidden_tracks]))
        self.tracks.clear()
        for track_id in ids:
            title = titles.get(track_id, self.tr("{track} (недоступна здесь)").format(track=track_id))
            item = QListWidgetItem(title, self.tracks)
            item.setData(Qt.ItemDataRole.UserRole, track_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if track_id in settings.hidden_tracks else Qt.CheckState.Checked)
            item.setToolTip(title)

    def _load_profiles(self):
        chosen = self.profile.currentText() or self.controller.settings.active_track_profile
        self.profile.clear()
        self.profile.addItems(sorted(self.controller.settings.track_profiles))
        self.profile.setCurrentText(chosen)
        available = self.profile.count() > 0
        self.apply_profile.setEnabled(available)
        self.delete_profile.setEnabled(available)

    def _draft(self):
        items = [self.tracks.item(index) for index in range(self.tracks.count())]
        return ([item.data(Qt.ItemDataRole.UserRole) for item in items],
                [item.data(Qt.ItemDataRole.UserRole) for item in items if item.checkState() == Qt.CheckState.Unchecked])

    def _move(self, delta):
        index = self.tracks.currentRow()
        target = index + delta
        if index >= 0 and 0 <= target < self.tracks.count():
            item = self.tracks.takeItem(index)
            self.tracks.insertItem(target, item)
            self.tracks.setCurrentItem(item)

    def _apply_layout(self):
        self.controller._ui_change(self.controller.set_track_layout, *self._draft())
        self._load_profiles()

    def _save_profile(self):
        self.controller._ui_change(self.controller.save_track_profile, self.profile_name.text(), *self._draft())
        self._load_profiles()

    def _apply_profile(self):
        self.controller._ui_change(self.controller.apply_track_profile, self.profile.currentText())
        self._load_layout()

    def _delete_profile(self):
        self.controller._ui_change(self.controller.delete_track_profile, self.profile.currentText())
        self._load_profiles()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Дорожки таймлайна"))
        self.help_label.setText(self.tr("Отметьте видимые дорожки. Измените порядок перетаскиванием или кнопками. Примените вид или сохраните его как профиль."))
        for button, text in ((self.up, self.tr("Выше")), (self.down, self.tr("Ниже")),
                             (self.apply_profile, self.tr("Применить профиль")),
                             (self.delete_profile, self.tr("Удалить")), (self.save_profile, self.tr("Сохранить профиль"))):
            button.setText(text)
            button.setAccessibleName(text)
        self.tracks.setAccessibleName(self.tr("Видимость и порядок дорожек"))
        self.profile.setAccessibleName(self.tr("Сохранённые профили дорожек"))
        self.profile_name.setPlaceholderText(self.tr("Название профиля"))
        self.profile_name.setAccessibleName(self.tr("Название профиля дорожек"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
