"""Inline collapsible settings panel replacing the modal dialog."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGroupBox,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..adapters.cv_panel_authoring import PreparedSequenceCVAuthoring

_ISSUE_TEXT = {
    "sequence_provider_params_invalid": QT_TRANSLATE_NOOP(
        "SequenceInlineSettingsPanel", "параметры операции не прошли проверку"
    ),
    "sequence_provider_param_validation_failed": QT_TRANSLATE_NOOP(
        "SequenceInlineSettingsPanel", "не удалось проверить параметры"
    ),
    "sequence_seed_bbox_required": QT_TRANSLATE_NOOP(
        "SequenceInlineSettingsPanel", "нужна исходная рамка на опорном кадре"
    ),
    "sequence_camera_calibration_required": QT_TRANSLATE_NOOP(
        "SequenceInlineSettingsPanel", "требуется калибровка камеры"
    ),
    "sequence_capability_unavailable": QT_TRANSLATE_NOOP(
        "SequenceInlineSettingsPanel", "операция недоступна в текущем окружении"
    ),
}


class SequenceInlineSettingsPanel(QGroupBox):
    """Collapsible inline host for the existing CV parameter editor."""

    def __init__(
        self,
        *,
        authoring_host,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(self.tr("③ Параметры шага"), parent)
        self.setObjectName("sequence_inline_settings_panel")
        self.setCheckable(True)
        self.setChecked(True)
        self.toggled.connect(self._on_toggled)

        self._authoring_host = authoring_host
        self._handoff: PreparedSequenceCVAuthoring | None = None
        self._editor_mounted = False
        self._syncing_direction = False

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self._content = QWidget(self)
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)

        # --- Summary ---
        self.method_label = QLabel("—", self._content)
        self.method_label.setObjectName("sequence_inline_settings_method")
        self.method_label.setWordWrap(True)
        content_layout.addWidget(self.method_label)

        self.range_label = QLabel("—", self._content)
        self.range_label.setObjectName("sequence_inline_settings_range")
        content_layout.addWidget(self.range_label)

        # --- Direction ---
        self.direction_box = QComboBox(self._content)
        self.direction_box.setObjectName("sequence_inline_settings_direction")
        self.direction_box.setToolTip(
            self.tr("Направление обработки зафиксированного диапазона.")
        )
        self.direction_box.currentIndexChanged.connect(self._direction_index_changed)
        content_layout.addWidget(self.direction_box)

        # --- Status ---
        self.status_label = QLabel(
            self.tr("Параметры шага ещё не загружены."),
            self._content,
        )
        self.status_label.setObjectName("sequence_inline_settings_status")
        self.status_label.setWordWrap(True)
        content_layout.addWidget(self.status_label)

        # --- Editor scroll area ---
        self.editor_scroll = QScrollArea(self._content)
        self.editor_scroll.setObjectName("sequence_inline_settings_scroll")
        self.editor_scroll.setWidgetResizable(True)
        self.editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.editor_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.editor_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.editor_scroll.setMinimumHeight(120)
        self.editor_host = QWidget(self.editor_scroll)
        self.editor_host.setObjectName("sequence_inline_settings_editor_host")
        editor_layout = QVBoxLayout(self.editor_host)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)
        self.editor_scroll.setWidget(self.editor_host)
        content_layout.addWidget(self.editor_scroll, 1)

        root.addWidget(self._content)

        # --- Listen to authoring state ---
        state_changed = getattr(
            self._authoring_host,
            "sequence_authoring_state_changed",
            None,
        )
        connect_state = getattr(state_changed, "connect", None)
        if callable(connect_state):
            connect_state(self._accept_authoring_state)

        self.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )

    @property
    def handoff(self) -> PreparedSequenceCVAuthoring | None:
        return self._handoff

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("③ Параметры шага"))
        self.direction_box.setToolTip(
            self.tr("Направление обработки зафиксированного диапазона.")
        )
        if self._handoff is None:
            self.status_label.setText(
                self.tr("Параметры шага ещё не загружены.")
            )
            return
        self._render_handoff(self._handoff)
        self._accept_authoring_state(
            getattr(self._authoring_host, "sequence_authoring_state", None)
        )

    @property
    def is_collapsed(self) -> bool:
        return not self.isChecked()

    def set_collapsed(self, collapsed: bool) -> None:
        """Collapse or expand the settings panel."""
        self.setChecked(not collapsed)

    def show_for_handoff(
        self,
        handoff: PreparedSequenceCVAuthoring,
    ) -> None:
        """Accept a typed binding and mount its editor inline."""
        if not isinstance(handoff, PreparedSequenceCVAuthoring):
            raise TypeError("Inline settings require PreparedSequenceCVAuthoring.")
        accept = getattr(
            self._authoring_host,
            "accept_sequence_authoring_handoff",
            None,
        )
        mount = getattr(
            self._authoring_host,
            "mount_sequence_settings_editor",
            None,
        )
        if not callable(accept) or not callable(mount):
            raise RuntimeError(
                "Sequence CV authoring host has no compact settings seam."
            )

        self._release_editor()
        self._handoff = handoff
        self._render_handoff(handoff)
        accept(handoff)
        editor = mount(self.editor_host)
        if editor is None:
            raise RuntimeError(
                "Sequence CV authoring host did not provide a settings editor."
            )
        self._editor_mounted = True
        self._sync_direction_options()
        self._accept_authoring_state(
            getattr(
                self._authoring_host,
                "sequence_authoring_state",
                None,
            )
        )
        self.setChecked(True)
        self.setVisible(True)

    def release(self) -> None:
        """Release the editor and hide the panel."""
        self._release_editor()
        self._handoff = None
        self.setVisible(False)

    def _release_editor(self) -> None:
        if self._editor_mounted:
            release = getattr(
                self._authoring_host,
                "release_sequence_settings_editor",
                None,
            )
            if callable(release):
                release(self.editor_host)
            self._editor_mounted = False

    def _render_handoff(self, handoff: PreparedSequenceCVAuthoring) -> None:
        request = handoff.request
        method = str(request.method_id or request.provider_id or "—")
        self.method_label.setText(self.tr("Операция: {method}").format(method=method))
        self.range_label.setText(
            self.tr("Кадры {start}–{end} · опорный {anchor}").format(
                start=request.scope.start_frame,
                end=request.scope.end_frame,
                anchor=request.scope.anchor_frame,
            )
        )

    def _sync_direction_options(self) -> None:
        options_getter = getattr(
            self._authoring_host,
            "sequence_settings_direction_options",
            None,
        )
        current_getter = getattr(
            self._authoring_host,
            "sequence_settings_direction",
            None,
        )
        options = tuple(options_getter()) if callable(options_getter) else ()
        current = current_getter() if callable(current_getter) else ""
        self._syncing_direction = True
        try:
            self.direction_box.clear()
            for label, value in options:
                self.direction_box.addItem(str(label), str(value))
            index = self.direction_box.findData(str(current))
            if index >= 0:
                self.direction_box.setCurrentIndex(index)
            self.direction_box.setEnabled(bool(options))
        finally:
            self._syncing_direction = False

    def _direction_index_changed(self, index: int) -> None:
        if self._syncing_direction or index < 0:
            return
        setter = getattr(
            self._authoring_host,
            "set_sequence_settings_direction",
            None,
        )
        value = str(self.direction_box.itemData(index) or "")
        if callable(setter):
            try:
                setter(value)
            except Exception as exc:
                self.status_label.setText(str(exc))

    def _accept_authoring_state(self, state) -> None:
        handoff = self._handoff
        if handoff is None or state is None:
            return
        if int(getattr(state, "request_revision", -1)) != int(
            handoff.request.request_revision
        ):
            return
        if bool(getattr(state, "ready", False)):
            self.status_label.setText(self.tr("✅ Настройки готовы к запуску."))
            self.status_label.setStyleSheet("color: #2e7d32;")
            return
        translated_issues = []
        for item in tuple(getattr(state, "issue_codes", ()) or ()):
            issue_code = str(item)
            if not issue_code:
                continue
            source = _ISSUE_TEXT.get(issue_code, issue_code)
            translated_issues.append(
                QCoreApplication.translate("SequenceInlineSettingsPanel", source)
            )
        issues = ", ".join(translated_issues)
        self.status_label.setText(
            self.tr("❌ Настройки не готовы: {issues}").format(
                issues=issues or self.tr("причина не указана")
            )
        )
        self.status_label.setStyleSheet("color: #c62828;")

    def _on_toggled(self, checked: bool) -> None:
        self._content.setVisible(checked)


__all__ = ["SequenceInlineSettingsPanel"]
