from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal

from ai_agent.chat import AgentWorkspaceStateStore, AgentWorkspaceStore
from ai_agent.ui.model_training_workspace import ModelTrainingAgentWorkspaceWindow
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.model_training_agent import capture_context
from learning_workspace.training_agent_profile import capture_training_agent_dataset_profile
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from tests.settings_test_double import MutableSettingsTestDouble, SettingsPatchTestDouble
from tests.test_learning_workspace_gui import _main_window, _missing_ml_runtime_snapshot
from tests.test_learning_workspace_gui import _image_sample
from tests.test_ai_agent_model_training import _FakeRuntime
from tests.test_training_agent_context import _context, _request
from ai_agent.adapters.model_training import ModelTrainingAgentPort
from learning_data import (
    BinaryInstanceMask, DetectionDraftStore, ImageClassDefinition,
    NewDetectionObject, NewSegmentationInstance, SegmentationDraftStore,
)
from project_core import ArtifactStore
from visual_authoring import GeometryBounds


class Settings(MutableSettingsTestDouble, SettingsPatchTestDouble):
    def __init__(self):
        self.values = {"ai_agent.enabled": True, "ai_agent.agent.default_backend": "custom"}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value


@pytest.fixture
def workspace(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.load_snapshot",
                        lambda self: _missing_ml_runtime_snapshot())
    class VoiceHandler(QObject):
        editor_activity_changed = Signal(bool)
        current_request = None

    window = _main_window()
    window.ui_manager.voice_annotation_handler = VoiceHandler(window)
    window.ui_manager.forget_dictation = lambda _field: None
    window.settings_manager = Settings()
    window.program_mode_transition_service = SimpleNamespace(publish_current_state=lambda: SimpleNamespace(effective_mode="general"))
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path / "learning")
    assert coordinator._open_bundled_demo_dataset()
    service = LLMProfileService(window.settings_manager)
    service.save_profile(LLMProfile("learning", "Learning", "direct", "openai/test-model"))
    service.set_role_selection("model_training", "learning", "openai/test-model")

    class IsolatedWorkspace(ModelTrainingAgentWorkspaceWindow):
        def __init__(self, **kwargs):
            super().__init__(**kwargs,
                             store=AgentWorkspaceStore(sessions_root=tmp_path / "chat", mirror_project_history=False),
                             state_store=AgentWorkspaceStateStore(tmp_path / "chat-state.json"))

    monkeypatch.setattr("ai_agent.ui.model_training_workspace.ModelTrainingAgentWorkspaceWindow", IsolatedWorkspace)
    yield coordinator
    coordinator.shutdown()


def test_actual_learning_button_opens_reuses_refreshes_and_closes_read_only_chat(workspace, qtbot):
    button = workspace.model_training_agent_button
    assert button.isVisible()
    assert button.accessibleName()
    assert button.toolTip()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert hasattr(workspace.learning_page, "model_training_agent_workspace"), workspace.dataset_panel.status_label.text()
    window = workspace.learning_page.model_training_agent_workspace
    qtbot.addWidget(window)
    qtbot.waitUntil(window.isVisible)
    assert window.windowModality() == Qt.WindowModality.NonModal
    assert window.views.llm_model_selector._role == "model_training"
    assert window.training_context_view.isReadOnly()
    assert not window.views.frame_attachment.isVisible()
    first = window.context.metadata["model_training_context_digest"]
    workspace.training_panel.epochs_spin.setValue(workspace.training_panel.epochs_spin.value() + 1)
    qtbot.mouseClick(window.training_context_refresh_btn, Qt.MouseButton.LeftButton)
    assert window.context.metadata["model_training_context_digest"] != first
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert workspace.learning_page.model_training_agent_workspace is window
    window.close()
    assert not window.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert workspace.learning_page.model_training_agent_workspace is window
    workspace.shutdown()
    assert not window.isVisible()


def test_learning_projection_omits_test_images_paths_and_mutation_authority(workspace):
    context = capture_context(workspace)
    document = context.to_document()
    assert document["privacy"]["raw_content_access"] == "denied"
    assert document["policy"]["allowed_actions"] == []
    assert document["dataset"]["train_sample_count"] > 0
    assert document["dataset"]["validation_sample_count"] > 0
    assert document["dataset"]["train_sample_count"] + document["dataset"]["validation_sample_count"] < workspace.current_store.summary().active_sample_count
    assert document["runtime"]["status"] == "missing"
    encoded = json.dumps(document)
    assert str(workspace._scope_root) not in encoded
    assert "artifact_ref" not in encoded
    assert "sample_id" not in encoded
    assert "class-a" not in encoded


def test_missing_learning_role_has_friendly_blocker_without_fallback(workspace, qtbot):
    service = LLMProfileService(workspace._settings_manager)
    service.set_role_selection("model_training", "", "")
    service.set_role_selection("agent", "learning", "openai/test-model")
    qtbot.mouseClick(workspace.model_training_agent_button, Qt.MouseButton.LeftButton)
    assert not hasattr(workspace.learning_page, "model_training_agent_workspace")
    assert "Помощник обучения" in workspace.dataset_panel.status_label.text()
    assert "Настройте" in workspace.dataset_panel.status_label.text()


def test_learning_window_has_separate_local_state_from_general_agent(qtbot, tmp_path, monkeypatch):
    generic = tmp_path / "workspace_state.json"
    generic.write_text('{"schema_version":1,"selected_session_id":"selector-chat","active_tab":"actions"}')
    monkeypatch.setattr("ai_agent.ui.model_training_workspace.default_workspace_state_path", lambda: generic)
    window = ModelTrainingAgentWorkspaceWindow(
        runtime=_FakeRuntime(), port=ModelTrainingAgentPort(_context),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
    )
    qtbot.addWidget(window)
    assert window.state_store.path.name == "model_training_workspace_state.json"
    assert window.state_store.path != generic
    window.close()
    assert "selector-chat" in generic.read_text()


@pytest.mark.parametrize("store_type", [DetectionDraftStore, SegmentationDraftStore])
def test_object_task_profile_uses_current_split_without_publishing_or_exposing_test(tmp_path, store_type):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = store_type.create(tmp_path / "draft.sqlite", draft_id="dataset:object", name="Object dataset")
    try:
        store.add_classes((ImageClassDefinition("class-a", "A", "#336699"), ImageClassDefinition("class-b", "B", "#993366")), expected_revision=store.revision)
        samples = tuple(_image_sample(tmp_path, artifacts, index=index) for index in range(6))
        store.add_samples(samples, expected_revision=store.revision)
        for index, sample in enumerate(samples):
            class_id = "class-a" if index % 2 else "class-b"
            if store_type is DetectionDraftStore:
                store.add_object(NewDetectionObject(f"object:{index}", sample.sample_id, class_id, GeometryBounds(1, 1, 3, 2)), expected_revision=store.revision)
            else:
                mask = BinaryInstanceMask.from_foreground_indices(width=12, height=8, indices=(13, 14, 25, 26))
                store.add_instance(NewSegmentationInstance(f"instance:{index}", sample.sample_id, class_id, mask), expected_revision=store.revision)
        revision = store.revision
        before = sorted(str(path.relative_to(artifacts.root_dir)) for path in artifacts.root_dir.rglob("*") if path.is_file())
        profile = capture_training_agent_dataset_profile(store, recipe=_request().current_recipe)
        assert profile.train_sample_count > 0
        assert profile.validation_sample_count > 0
        assert profile.train_sample_count + profile.validation_sample_count < 6
        assert profile.object_count + profile.instance_count == profile.train_sample_count + profile.validation_sample_count
        assert store.revision == revision
        after = sorted(str(path.relative_to(artifacts.root_dir)) for path in artifacts.root_dir.rglob("*") if path.is_file())
        assert after == before
    finally:
        store.close()
