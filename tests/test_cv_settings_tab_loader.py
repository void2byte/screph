from types import SimpleNamespace

from gui.cv_settings_tab import _load_cv_subtab_class


def test_load_cv_subtab_class_resolves_static_internal_pages():
    expected = {
        ("models_tab.py", "SamModelsTab"),
        ("omniparser_models_tab.py", "OmniParserModelsTab"),
        ("capture_settings_tab.py", "CaptureSettingsTab"),
        ("pipeline_settings_tab.py", "PipelineMethodFlowSettingsTab"),
    }

    assert {
        (module_name, _load_cv_subtab_class(module_name, class_name).__name__)
        for module_name, class_name in expected
    } == expected


def test_omniparser_settings_open_without_importing_inference_runtime(
    qt_application, tmp_path, monkeypatch,
):
    import builtins

    from PySide6.QtCore import QCoreApplication, QEvent
    from runtime.dependencies import RuntimeDependencyService
    from runtime.dependencies.state_store import RuntimeDependencySnapshot
    from settings_modules.settings_manager import SettingsManager
    from vision.omniparser import model_manager

    manager = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(model_manager, "OMNIPARSER_MODELS_DIR", str(tmp_path / "models"))
    snapshot_reads = []

    def load_snapshot(_service):
        snapshot_reads.append(True)
        return RuntimeDependencySnapshot.empty()

    def unexpected_probe(_service):
        raise AssertionError("Opening settings must not probe an inference environment")

    monkeypatch.setattr(RuntimeDependencyService, "load_snapshot", load_snapshot)
    monkeypatch.setattr(RuntimeDependencyService, "refresh_status", unexpected_probe)
    original_import = builtins.__import__

    def import_without_torch(name, *args, **kwargs):
        if name == "torch" or name.startswith("torch."):
            raise AssertionError("Opening settings must not import PyTorch")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_torch)
    page_type = _load_cv_subtab_class("omniparser_models_tab.py", "OmniParserModelsTab")
    page = page_type(manager)
    try:
        page.load_settings()
        page.retranslate_ui()
        assert snapshot_reads == [True]
        assert page.ml_runtime_status_label.text()
        page.gpu_checkbox.setChecked(not page.gpu_checkbox.isChecked())
        assert manager.get_setting("omniparser.gpu_enabled") == page.gpu_checkbox.isChecked()
        requested = []
        page.runtime_dependencies_requested.connect(requested.append)
        page.ml_runtime_open_button.click()
        assert requested == ["ml.runtime"]
    finally:
        page.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_omniparser_guide_opens_from_the_settings_page(monkeypatch):
    import os
    import sys

    opened = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    page_type = _load_cv_subtab_class("omniparser_models_tab.py", "OmniParserModelsTab")
    page_type._open_documentation(None)
    assert [os.path.basename(path) for path in opened] == ["OMNIPARSER.md"]


def test_sam_cancel_requests_cooperative_interruption_and_retains_thread(monkeypatch):
    sam_models_tab = _load_cv_subtab_class("models_tab.py", "SamModelsTab")
    assert sam_models_tab is not None
    class FakeDialog:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class FakeThread:
        def __init__(self):
            self.interruption_requested = False

        def requestInterruption(self):
            self.interruption_requested = True

    provision_dialog = FakeDialog()
    provision_thread = FakeThread()
    target = SimpleNamespace(
        _sam_provision_dialog=provision_dialog,
        _sam_provision_thread=provision_thread,
    )

    sam_models_tab._cancel_sam_provision(target)

    assert provision_dialog.closed
    assert provision_thread.interruption_requested
    assert target._sam_provision_thread is provision_thread

    from PySide6.QtCore import QObject
    from screen_selector.cv.methods.core import model_preloader

    class FakePreloader(QObject):
        def __init__(self):
            super().__init__()
            self.cancelled_for = []

        def cancel_for(self, owner):
            self.cancelled_for.append(owner)

    preloader = FakePreloader()
    monkeypatch.setattr(model_preloader, "_controller", preloader)
    target = SimpleNamespace()
    model_preloader.cancel_preload(target)
    assert preloader.cancelled_for == [target]
