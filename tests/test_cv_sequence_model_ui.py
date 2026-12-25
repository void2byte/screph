"""Sequence model preparation uses fake weights and an isolated environment port."""

from dataclasses import replace
from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from screen_selector.cv.panel import sequence_model_setup as setup
from screen_selector.cv.panel.sequence_parameters import SequenceChoiceControl, parameter_contract
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.cv.providers import build_default_temporal_provider_registry
from tests.test_cv_video_workspace import _Capture, _panel


def _param(name, values, default):
    return SimpleNamespace(name=name, label=name, kind="choice", default=default,
        choices=tuple((value, value.upper()) for value in values))


def _descriptor():
    original = build_default_temporal_provider_registry().descriptors()[0]
    return SimpleNamespace(provider_id="model.fixture", display_name="Model fixture",
        model_adapter_id="torchvision.raft_small", runtime_component_id="ml.runtime",
        requires_seed_bbox=False, available=True, capability=original.capability,
        params=(_param("model_id", ("raft-small", "raft-large"), "raft-small"),
                _param("device", ("cpu", "cuda"), "cpu")))


class _Environment:
    def __init__(self, tmp_path):
        self.path = tmp_path / "weights.pth"
        self.calls = []

    def model_path(self, _model_id):
        return self.path

    def install_model(self, model_id, download_to):
        self.calls.append(("install", model_id, get_ident()))
        download_to(self.path)
        return self.path

    def check_model(self, model_id, adapter_id, device, *, parameters, cancellation_callback):
        self.calls.append(("check", model_id, device, get_ident()))
        assert not cancellation_callback()
        assert "model_id" not in parameters and "device" not in parameters
        return {"status": "valid"}


def _card(qtbot, tmp_path, monkeypatch):
    asset = replace(setup.sequence_model_asset("raft-small"), size_bytes=4)
    monkeypatch.setattr(setup, "sequence_model_asset", lambda _id: asset)
    environment = _Environment(tmp_path)
    panel = SimpleNamespace(mw=SimpleNamespace())
    card = setup.SequenceModelSetupCard(panel)
    qtbot.addWidget(card)
    card.bind_selection(_descriptor(), {"model_id": "raft-small", "device": "cpu"}, environment)
    card.show()
    return card, environment


def test_choice_controls_roundtrip_and_agent_contract(qtbot, tmp_path):
    descriptor = _descriptor()
    environment = _Environment(tmp_path)
    registry = SimpleNamespace(descriptors=lambda: (descriptor,), sequence_model_environment=environment,
        normalize_params=lambda _provider, params: dict(params))
    panel = _panel(mw=SimpleNamespace(temporal_provider_registry=registry,
        screen_capture_widget=_Capture(), capture_temporal_source_service=None, temporal_run_service=None))
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    assert workspace.effective_params() == {"model_id": "raft-small", "device": "cpu"}
    model = workspace.sequence_parameter_widget("model_id")
    device = workspace.sequence_parameter_widget("device")
    assert isinstance(model, SequenceChoiceControl)
    model.set_value("raft-large")
    device.set_value("cuda")
    assert workspace.effective_params() == {"model_id": "raft-large", "device": "cuda"}
    assert workspace.sequence_model_setup._params == workspace.effective_params()
    contract = parameter_contract(workspace)
    assert contract["properties"]["device"] == {"type": "string", "enum": ["cpu", "cuda"]}
    workspace.retranslate_ui()
    assert model.value() == "raft-large"
    assert device.value() == "cuda"
    workspace._sequence_authoring_handoff = SimpleNamespace(request=SimpleNamespace(provider_id=descriptor.provider_id))
    workspace._publish_sequence_authoring_state = lambda: None
    workspace.configure_sequence(patch={"model_id": "raft-small", "device": "cpu"})
    assert workspace.effective_params() == {"model_id": "raft-small", "device": "cpu"}
    with pytest.raises(ValueError, match="contract_rejected"):
        workspace.configure_sequence(patch={"device": "automatic"})
    assert device.value() == "cpu"
    with pytest.raises(ValueError, match="rejected_value"):
        device.set_value("automatic")
    assert device.value() == "cpu"
    panel.active_temporal_run_id = "saved-run"
    panel.temporal_run_query_service = SimpleNamespace(
        get_run_config=lambda _run: {"processor_id": descriptor.provider_id,
            "params": {"model_id": "raft-large", "device": "cuda"}},
        get_run_input_snapshot=lambda _run: {"entries": []})
    assert workspace._restore_active_run_params()
    assert workspace.effective_params() == {"model_id": "raft-large", "device": "cuda"}
    # The shared inline editor mounts the same parameters column and model card.
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    host = QWidget()
    QVBoxLayout(host)
    qtbot.addWidget(host)
    workspace.mount_sequence_settings_editor(host)
    assert workspace.sequence_model_setup.parentWidget() is workspace.parameters_column_widget
    assert workspace.parameters_column_widget.parentWidget() is host
    workspace.release_sequence_settings_editor(host)


def test_file_presence_never_claims_model_ready(qtbot, tmp_path, monkeypatch):
    card, environment = _card(qtbot, tmp_path, monkeypatch)
    assert card._status == "missing"
    environment.path.write_bytes(b"fake")
    card.bind_selection(_descriptor(), {"model_id": "raft-small", "device": "cuda"}, environment)
    assert card._status == "unchecked"
    assert environment.calls == []
    assert "SHA-256" in card.install_button.toolTip()


def test_install_and_check_are_explicit_background_jobs(qtbot, tmp_path, monkeypatch):
    card, environment = _card(qtbot, tmp_path, monkeypatch)
    downloads = []
    def download(**options):
        downloads.append(options)
        options["progress_callback"]("weights", 2, 4)
        options["destination"].write_bytes(b"fake")
    monkeypatch.setattr(setup, "download_url_to_file", download)
    gui_thread = get_ident()
    qtbot.mouseClick(card.install_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert card._status == "unchecked"
    assert downloads[0]["max_bytes"] == 4
    assert downloads[0]["url"].startswith("https://download.pytorch.org/")
    assert card.install_button.isEnabled()
    assert card.cancel_button.isHidden()
    qtbot.mouseClick(card.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert card._status == "checked"
    assert all(call[-1] != gui_thread for call in environment.calls)
    card.bind_selection(_descriptor(), {"model_id": "raft-small", "device": "cuda"}, environment)
    assert card._status == "unchecked"


def test_install_failure_and_dependencies_repair(qtbot, tmp_path, monkeypatch):
    card, environment = _card(qtbot, tmp_path, monkeypatch)
    def download(**_options):
        raise RuntimeError("fixture transfer failed")
    monkeypatch.setattr(setup, "download_url_to_file", download)
    qtbot.mouseClick(card.install_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert card._status == "failed"
    assert "fixture transfer failed" in card.status_label.text()
    assert card.install_button.isEnabled()
    opened = []
    card._panel.mw.open_runtime_dependencies_settings = opened.append
    qtbot.mouseClick(card.dependencies_button, Qt.MouseButton.LeftButton)
    assert opened == ["ml.runtime"]


def test_cancel_check_and_change_selection_ignore_late_result(qtbot, tmp_path, monkeypatch):
    card, environment = _card(qtbot, tmp_path, monkeypatch)
    entered, release, cancelled = Event(), Event(), Event()
    def check(_model, _adapter, _device, **options):
        entered.set()
        assert release.wait(3)
        if options["cancellation_callback"]():
            cancelled.set()
            raise RuntimeError("cancelled isolated worker")
        return {"status": "valid"}
    environment.check_model = check
    qtbot.mouseClick(card.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    assert not card.install_button.isEnabled()
    qtbot.mouseClick(card.cancel_button, Qt.MouseButton.LeftButton)
    release.set()
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert cancelled.is_set()
    assert card._status == "cancelled"
    entered.clear()
    release.clear()
    qtbot.mouseClick(card.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    card.bind_selection(_descriptor(), {"model_id": "raft-large", "device": "cpu"}, environment)
    release.set()
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert card._params["model_id"] == "raft-large"
    assert card._status == "missing"


def test_shutdown_cancels_worker_without_gui_wait(qtbot, tmp_path, monkeypatch):
    card, environment = _card(qtbot, tmp_path, monkeypatch)
    entered, release, cancelled = Event(), Event(), Event()
    def check(_model, _adapter, _device, **options):
        entered.set()
        assert release.wait(3)
        if options["cancellation_callback"]():
            cancelled.set()
        return {"status": "valid"}
    environment.check_model = check
    qtbot.mouseClick(card.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    card.shutdown()
    release.set()
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert cancelled.is_set()


def test_download_cancel_restores_controls(qtbot, tmp_path, monkeypatch):
    card, _environment = _card(qtbot, tmp_path, monkeypatch)
    entered, release = Event(), Event()
    def download(**options):
        entered.set()
        assert release.wait(3)
        options["cancellation_callback"]()
        pytest.fail("cancelled download continued")
    monkeypatch.setattr(setup, "download_url_to_file", download)
    qtbot.mouseClick(card.install_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    qtbot.mouseClick(card.cancel_button, Qt.MouseButton.LeftButton)
    release.set()
    qtbot.waitUntil(lambda: not card.is_running, timeout=3000)
    assert card._status == "cancelled"
    assert card.install_button.isEnabled()


def test_models_disable_common_roi_and_allow_explicit_clear(qtbot, tmp_path):
    from PySide6.QtCore import QRectF
    descriptor = _descriptor()
    classic = SimpleNamespace(**{**vars(descriptor), "provider_id": "classic.fixture", "model_adapter_id": ""})
    registry = SimpleNamespace(descriptors=lambda: (classic, descriptor), sequence_model_environment=_Environment(tmp_path))
    panel = _panel(last_roi_rect=QRectF(1, 2, 10, 12), mw=SimpleNamespace(temporal_provider_registry=registry,
        screen_capture_widget=_Capture(), capture_temporal_source_service=None, temporal_run_service=None))
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace.show()
    qtbot.mouseClick(workspace.analysis_roi_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(workspace.exclusion_btn, Qt.MouseButton.LeftButton)
    assert workspace.effective_params()["analysis_roi"] == [1, 2, 10, 12]
    assert workspace.effective_params()["exclusion_masks"] == [[1, 2, 10, 12]]
    workspace.provider_box.setCurrentIndex(1)
    assert not workspace.analysis_roi_btn.isEnabled()
    assert not workspace.exclusion_btn.isEnabled()
    assert "SAM" in workspace.analysis_roi_btn.toolTip()
    # Switching models does not silently discard existing authorship.
    assert "analysis_roi" in workspace.effective_params()
    assert workspace.clear_analysis_roi_btn.isEnabled()
    assert workspace.clear_exclusions_btn.isEnabled()
    qtbot.mouseClick(workspace.clear_analysis_roi_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(workspace.clear_exclusions_btn, Qt.MouseButton.LeftButton)
    assert "analysis_roi" not in workspace.effective_params()
    assert "exclusion_masks" not in workspace.effective_params()
    workspace.provider_box.setCurrentIndex(0)
    assert workspace.analysis_roi_btn.isEnabled()
    assert workspace.exclusion_btn.isEnabled()
