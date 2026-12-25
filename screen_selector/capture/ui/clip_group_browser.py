"""Owned window and read-only projection of Capture's semantic clip membership."""

from PySide6.QtCore import Qt, QSignalBlocker, QSize, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHeaderView, QHBoxLayout, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)


class _GroupTree(QTreeWidget):
    def sizeHint(self):
        return QSize(420, self.fontMetrics().height() * 5 + 12)

    def minimumSizeHint(self):
        return QSize(160, self.fontMetrics().height() * 2 + 12)


class ClipGroupBrowser(QWidget):
    """Groups expand to original clips; only the owner changes navigation state."""

    source_lane_visibility_changed = Signal(bool)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("captureClipGroups")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)
        heading = QHBoxLayout()
        self.title = QLabel(self)
        heading.addWidget(self.title, 1)
        self.all_clips = QCheckBox(self)
        self.all_clips.setObjectName("captureAllSourceClips")
        self.all_clips.toggled.connect(
            lambda _checked: self.source_lane_visibility_changed.emit(self.source_lane_visible)
        )
        heading.addWidget(self.all_clips)
        layout.addLayout(heading)
        self.tree = _GroupTree(self)
        self.tree.setObjectName("captureClipGroupTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setUniformRowHeights(True)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tree.currentItemChanged.connect(self._selected)
        layout.addWidget(self.tree, 1)
        self.empty_label = QLabel(self)
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)
        controller.clip_groups_changed.connect(self.refresh)
        controller.active_clip_group_changed.connect(self._sync_active)
        controller.frame_selected.connect(self._sync_frame)
        self.retranslate_ui()

    @property
    def source_lane_visible(self):
        return not bool(self.controller.get_clip_groups()) or self.all_clips.isChecked()

    def retranslate_ui(self):
        self.title.setText(self.tr("Клипы по разделам графа"))
        self.all_clips.setText(self.tr("Все исходные клипы"))
        self.all_clips.setToolTip(self.tr("Показать исходные клипы на общей шкале времени"))
        self.tree.setAccessibleName(self.tr("Группы клипов и исходные кадры"))
        self.empty_label.setText(self.tr("В проекте пока нет клипов по разделам графа."))
        self.tree.setToolTip(self.tr("Выберите раздел для перехода к ветке графа. Раскройте раздел и выберите исходный клип для перехода к его кадру."))
        self.refresh()

    def refresh(self):
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)[0]
                    for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        snapshot = self.controller.inspect_clip_groups()
        groups, clips = snapshot["clip_groups"], snapshot["clips"]
        by_id = {clip["clip_id"]: clip for clip in clips}
        with QSignalBlocker(self.tree):
            self.tree.clear()
            members = set()
            for group in groups:
                ids = group["member_clip_ids"]
                members.update(ids)
                count = sum(by_id[key]["frame_count"] for key in ids if key in by_id)
                item = QTreeWidgetItem(self.tree, [group["label"], self.tr("{count} кадров").format(count=count)])
                item.setData(0, Qt.ItemDataRole.UserRole, (group["group_id"], ""))
                item.setToolTip(0, group["label"])
                for key in ids:
                    if key in by_id:
                        self._add_clip(item, group["group_id"], by_id[key])
                item.setExpanded(group["group_id"] in expanded)
            ungrouped = [clip for clip in clips if clip["clip_id"] not in members]
            if groups and ungrouped:
                item = QTreeWidgetItem(self.tree, [self.tr("Без раздела"), str(len(ungrouped))])
                item.setData(0, Qt.ItemDataRole.UserRole, ("", ""))
                for clip in ungrouped:
                    self._add_clip(item, "", clip)
                item.setExpanded("" in expanded)
        self.tree.setVisible(bool(groups))
        self.empty_label.setVisible(not groups)
        self._sync_active(snapshot["active_clip_group_id"])
        self._sync_frame(self.controller.get_current_frame_number())
        self.source_lane_visibility_changed.emit(self.source_lane_visible)

    def _add_clip(self, parent, group_id, clip):
        first, last = int(clip["start_frame"]) + 1, int(clip["end_frame"]) + 1
        frame_text = self.tr("Кадр {first}").format(first=first) if first == last else self.tr("Кадры {first}–{last}").format(first=first, last=last)
        item = QTreeWidgetItem(parent, [str(clip["label"]), frame_text])
        item.setData(0, Qt.ItemDataRole.UserRole, (group_id, clip["clip_id"]))
        item.setToolTip(0, str(clip.get("source_path") or clip["label"]))

    def _selected(self, item, _previous):
        if item is None:
            return
        group_id, clip_id = item.data(0, Qt.ItemDataRole.UserRole)
        if group_id and not self.controller.activate_clip_group(group_id):
            self._sync_active(self.controller.active_clip_group_id)
            return
        if clip_id:
            # Resolve the current placement again: UI row offsets are not authority.
            clips = self.controller.inspect_clip_groups()["clips"]
            clip = next((row for row in clips if row["clip_id"] == clip_id), None)
            if clip is not None:
                self.controller.go_to_frame(int(clip["start_frame"]))

    def _sync_active(self, group_id):
        current = self.tree.currentItem()
        if current is not None and current.data(0, Qt.ItemDataRole.UserRole)[0] == group_id:
            return
        with QSignalBlocker(self.tree):
            for index in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(index)
                if item.data(0, Qt.ItemDataRole.UserRole)[0] == group_id:
                    self.tree.setCurrentItem(item)
                    self.tree.scrollToItem(item)
                    return
            self.tree.setCurrentItem(None)

    def _sync_frame(self, frame_index):
        clips = self.controller.inspect_clip_groups()["clips"]
        clip_id = next((row["clip_id"] for row in clips
                        if row["start_frame"] <= frame_index <= row["end_frame"]), None)
        with QSignalBlocker(self.tree):
            for index in range(self.tree.topLevelItemCount()):
                parent = self.tree.topLevelItem(index)
                for child_index in range(parent.childCount()):
                    child = parent.child(child_index)
                    group_id, member_id = child.data(0, Qt.ItemDataRole.UserRole)
                    if member_id == clip_id and group_id == self.controller.active_clip_group_id:
                        self.tree.setCurrentItem(child)
                        self.tree.scrollToItem(child)
                        return


class ClipGroupWindow(QWidget):
    """Closing hides the same browser; Capture owns its lifetime and state."""

    visibility_changed = Signal(bool)

    def __init__(self, controller, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("captureClipGroupWindow")
        self.browser = ClipGroupBrowser(controller, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.browser)
        self.resize(640, 480)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Клипы по разделам графа"))
        self.browser.retranslate_ui()

    def showEvent(self, event):
        self.browser.refresh()
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)
