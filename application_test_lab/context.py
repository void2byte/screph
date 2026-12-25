"""Live application context reached through the standard Selector launcher."""

from __future__ import annotations

from pathlib import Path
import sys


class ScenarioContext:
    def __init__(
        self,
        application,
        *,
        workspace_root: str | Path,
        python_executable: str | Path = sys.executable,
    ) -> None:
        self.application = application
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        self.python_executable = Path(python_executable).expanduser().resolve(
            strict=True
        )
        self.selector = None
        self.central_canvas = None
        self.latest_training_results: tuple[object, ...] = ()
        self._runtime_overridden = False
        self.session_tainted = False

    def ensure_selector(self):
        if self.selector is not None:
            return self.selector
        tray = self.application.tray_app
        if tray is None:
            raise RuntimeError("Standard ScreenSelectorTrayApp is unavailable")
        selector = tray.show_selector_window(
            learning_workspace_root=self.workspace_root
        )
        if selector is None:
            raise RuntimeError("Standard selector launcher returned no window")
        self.selector = selector
        self.central_canvas = selector.centralWidget()
        return selector

    def ensure_learning(self):
        return self.ensure_selector().learning_workspace

    def ensure_demo_dataset(self):
        from learning_data import ClassificationDraftStore

        coordinator = self.ensure_learning()
        coordinator.demo_dataset_action.trigger()
        store = coordinator.current_store
        if not isinstance(store, ClassificationDraftStore):
            raise RuntimeError("Demo dataset QAction did not open classification")
        return store

    def configure_test_ml_runtime(self) -> None:
        if self._runtime_overridden:
            return
        coordinator = self.ensure_learning()
        service = coordinator._runtime_dependency_service
        original = service.python_command_for_component

        def locate(component_id: str):
            if str(component_id) == "ml.runtime":
                return [str(self.python_executable)]
            return original(component_id)

        service.python_command_for_component = locate
        coordinator._ml_runtime_status = "valid"
        coordinator.training_panel.set_runtime_dependency_status(
            "valid",
            "Application Test Lab uses the selected verified Python runtime",
            repair_available=False,
        )
        self._runtime_overridden = True

