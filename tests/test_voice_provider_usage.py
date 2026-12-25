from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QComboBox, QLabel, QPushButton

from voice_control.provider_usage import ProviderUsage, ProviderUsageStore
from voice_control.session.contracts import (
    SessionTerminal,
    VoiceEventMetadata,
    VoiceSessionMode,
    VoiceTerminalStatus,
)
from voice_control.ui.provider_usage import ProviderUsageControl, ProviderUsageDialog


def _terminal(status, *, seconds: float) -> SessionTerminal:
    return SessionTerminal(
        metadata=VoiceEventMetadata(
            session_id="session-1",
            consumer_request_id="dictation",
            sequence=1,
            occurred_at=0.0,
            provider_id="google",
            mode=VoiceSessionMode.BATCH,
        ),
        status=status,
        audio_seconds=seconds,
    )


def test_local_usage_records_only_aggregate_audio_and_outcomes(tmp_path):
    store = ProviderUsageStore(tmp_path / "usage.json")
    store.record(_terminal(VoiceTerminalStatus.COMPLETED, seconds=7.5))
    store.record(_terminal(VoiceTerminalStatus.CANCELLED, seconds=2.5))

    usage = store.read_all()["google"]
    assert (usage.sessions, usage.completed, usage.cancelled) == (2, 1, 1)
    assert usage.audio_seconds == 10.0
    contents = store.path.read_text(encoding="utf-8")
    assert "dictation" not in contents
    assert "session-1" not in contents


def test_host_tracks_replayed_terminal_once(tmp_path):
    from voice_control.screph_integration.session_runtime import ScrephVoiceSessionRuntime

    store = ProviderUsageStore(tmp_path / "usage.json")
    runtime = ScrephVoiceSessionRuntime.__new__(ScrephVoiceSessionRuntime)
    runtime.provider_usage_store = store
    terminal = _terminal(VoiceTerminalStatus.COMPLETED, seconds=4)

    class _Handle:
        def subscribe(self, callback):
            callback(terminal)

    handle = _Handle()
    assert runtime._track_usage(handle) is handle
    assert store.read_all()["google"].sessions == 1


def test_corrupt_usage_file_does_not_interrupt_terminal_delivery(tmp_path):
    from voice_control.screph_integration.session_runtime import ScrephVoiceSessionRuntime

    store = ProviderUsageStore(tmp_path / "usage.json")
    store.path.write_text("{broken", encoding="utf-8")
    runtime = ScrephVoiceSessionRuntime.__new__(ScrephVoiceSessionRuntime)
    runtime.provider_usage_store = store
    terminal = _terminal(VoiceTerminalStatus.COMPLETED, seconds=4)

    class _Handle:
        def subscribe(self, callback):
            callback(terminal)

    handle = _Handle()
    assert runtime._track_usage(handle) is handle
    assert store.path.read_text(encoding="utf-8") == "{broken"


def test_usage_control_marks_local_time_and_account_quota_separately(qtbot, tmp_path, monkeypatch):
    from llm.core.chatgpt import ChatGPTLimit

    combo = QComboBox()
    button = QPushButton()
    qtbot.addWidget(combo)
    qtbot.addWidget(button)
    combo.addItem("", "google")
    combo.addItem("", "chatgpt")
    store = ProviderUsageStore(tmp_path / "usage.json")
    store.record(_terminal(VoiceTerminalStatus.COMPLETED, seconds=125))
    settings = SimpleNamespace(get_setting=lambda *_args: 300)
    control = ProviderUsageControl(combo, button, settings, store=store)
    control._cached_chatgpt_limits = lambda: (
        ChatGPTLimit("5 hours", 40.0, 300, None),
    )

    control.refresh({"google": "Google", "chatgpt": "ChatGPT"})

    assert "распознано" in combo.itemText(0)
    assert "40%" in combo.itemText(1)
    combo.setCurrentIndex(1)
    control.refresh_selected()
    assert "40%" in button.text()

    opened = []
    monkeypatch.setattr(ProviderUsageDialog, "exec", lambda self: opened.append(self))
    button.click()
    assert opened[0].objectName() == "voiceProviderUsageDialog"
    assert "ChatGPT" in opened[0].windowTitle()

    dialog = ProviderUsageDialog(
        provider_id="chatgpt",
        provider_name="ChatGPT",
        usage=ProviderUsage(),
        local_data_available=True,
        account_limits=control._account_limits,
        max_duration_seconds=300,
    )
    qtbot.addWidget(dialog)
    labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "использовано 40%" in labels
    assert "всего аккаунта" in labels
    assert "могут устареть" in labels


def test_voice_usage_files_are_in_privacy_inventory(monkeypatch, tmp_path):
    from data_privacy_center.contracts import InventoryRequest, InventoryStatus
    from voice_control.privacy import build_voice_usage_data_provider

    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))
    (tmp_path / "voice_provider_usage.json").write_text("{}", encoding="utf-8")
    (tmp_path / "litellm_transcription_usage.jsonl").write_text("{}\n", encoding="utf-8")
    provider = build_voice_usage_data_provider()

    snapshot = provider.inventory(InventoryRequest())[0]

    assert snapshot.area_id == "voice.usage.global"
    assert snapshot.status is InventoryStatus.READY
    assert snapshot.file_count == 2
