from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    PreparedSequenceCVAuthoring,
)
from screen_selector.cv.sequences.contracts import (
    SequenceAuthoringRequest,
    SequenceInputPattern,
    SequenceScope,
)
from screen_selector.cv.sequences.ui.inline_settings_panel import (
    SequenceInlineSettingsPanel,
)


def _handoff(*, revision: int = 1) -> PreparedSequenceCVAuthoring:
    snapshot = TemporalInputSnapshot(
        f"snapshot-{revision}",
        tuple(
            TemporalInputEntry(
                sequence,
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=frame,
                ),
            )
            for sequence, frame in enumerate(range(2, 8))
        ),
        "timeline-a",
        2,
    )
    request = SequenceAuthoringRequest(
        request_revision=revision,
        context_digest=f"digest-{revision}",
        project_ref="project-a.screph",
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_snapshot_ref=snapshot.snapshot_id,
        scope=SequenceScope(2, 7, 4),
        representative_frame=4,
        provider_id="motion.provider",
        method_id="detect_motion",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
    )
    return PreparedSequenceCVAuthoring(request, snapshot)


class _AuthoringHost(QWidget):
    sequence_authoring_state_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.editor = QWidget(self)
        self.editor.setObjectName("ownerControlledSequenceParams")
        self.accepted = []
        self.mounted_host = None
        self.direction = "forward"
        self._state = None

    @property
    def sequence_authoring_state(self):
        return self._state

    def accept_sequence_authoring_handoff(self, handoff) -> None:
        self.accepted.append(handoff)
        self._state = SimpleNamespace(
            request_revision=handoff.request.request_revision,
            ready=True,
            issue_codes=(),
        )
        self.sequence_authoring_state_changed.emit(self._state)

    def mount_sequence_settings_editor(self, host):
        if self.editor.parentWidget() is not host:
            self.editor.setParent(host)
            host.layout().addWidget(self.editor)
        self.mounted_host = host
        self.editor.show()
        return self.editor

    def release_sequence_settings_editor(self, host) -> None:
        if self.mounted_host is not host:
            return
        host.layout().removeWidget(self.editor)
        self.editor.setParent(self)
        self.mounted_host = None

    def sequence_settings_direction_options(self):
        return (("Вперёд", "forward"), ("Назад", "backward"))

    def sequence_settings_direction(self):
        return self.direction

    def set_sequence_settings_direction(self, direction: str) -> None:
        self.direction = direction


def test_sequence_inline_settings_mounts_and_releases_owner_editor(qtbot):
    host = _AuthoringHost()
    panel = SequenceInlineSettingsPanel(authoring_host=host)
    qtbot.addWidget(host)
    qtbot.addWidget(panel)
    handoff = _handoff()

    panel.show_for_handoff(handoff)

    assert panel.handoff is handoff
    assert host.accepted == [handoff]
    assert host.editor.parentWidget() is panel.editor_host
    assert "Кадры 2–7" in panel.range_label.text()
    assert "Настройки готовы" in panel.status_label.text()

    panel.set_collapsed(True)
    assert panel.is_collapsed
    panel.set_collapsed(False)
    assert not panel.is_collapsed

    backward = panel.direction_box.findData("backward")
    panel.direction_box.setCurrentIndex(backward)
    assert host.direction == "backward"

    panel.release()
    assert host.mounted_host is None
    assert host.editor.parentWidget() is host
    assert panel.isHidden()
