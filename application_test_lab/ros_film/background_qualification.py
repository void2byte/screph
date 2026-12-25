"""Native A/B navigation while the exact recorded CV response is pending."""
from copy import copy, deepcopy
from dataclasses import replace
from threading import Event
from time import monotonic

from PySide6.QtWidgets import QAbstractButton

from llm.core.errors import LLMCancelledError


class _GatedReplay:
    def __init__(self, runtime):
        if runtime.mode != "replay" or runtime.delegate is not None:
            raise ValueError("Navigation qualification only pauses offline replay")
        self.runtime = runtime
        self.entered, self.release = Event(), Event()

    def __getattr__(self, name):
        return getattr(self.runtime, name)

    def invoke(self, request):
        self.entered.set()
        deadline = monotonic() + 90
        while not self.release.is_set():
            if self.runtime.cancel.is_set() or request.cancel_requested and request.cancel_requested():
                raise LLMCancelledError("Navigation qualification cancelled")
            if monotonic() >= deadline:
                raise RuntimeError("Native navigation did not release the recorded response")
            self.release.wait(.05)
        return self.runtime.invoke(request)


class BackgroundNavigationQualification:
    def __init__(self, ex):
        self.ex = ex

    def install(self, session):
        self.session = session
        self.gate = None
        def wrap(runtime):
            if self.gate is None:
                self.gate = _GatedReplay(runtime)
            return self.gate
        session.transport_override = wrap
        self.ex.defer(lambda: self.gate is not None and self.gate.release.set())

    def navigate(self, *, apply_proposal):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key
        ex, panel = self.ex, self.ex.panel
        yield ex.wait(lambda: self.gate is not None and self.gate.entered.is_set(),
                      "Ответ настройки A ожидает завершения работы с Canvas", 25)
        self.session.window.showMinimized()
        ex.selector.showMaximized()
        ex.selector.raise_()
        ex.set_host(ex.selector)
        original_id = self.session.element_id
        original = ex.canvas.elements_map[original_id]
        original_runs = {str(getattr(item, "cv_run_id", "")) for item in original.image_series}
        original_navigation = getattr(ex.navigation, "parts", ex.navigation)
        navigation = copy(original_navigation)
        navigation.contract = replace(navigation.contract, roi=(12, 12, 96, 84))
        yield from navigation.region()
        other_id = navigation.element_id
        if other_id == original_id or self.session.cleanup_ready():
            raise AssertionError("Native Canvas did not create B while A was pending")
        other = ex.canvas.elements_map[other_id]
        baseline = (get_current_algo_mode_key(panel), deepcopy(panel.method_params_editor.get_params()),
                    tuple(getattr(item, "cv_run_id", "") for item in other.image_series))
        ex.screenshot("background-a-pending-b-selected")
        self.gate.release.set()
        yield from apply_proposal()
        yield ex.wait(self.session.cleanup_ready, "Результат A сохранён при выбранной рамке B", 45)
        other = ex.canvas.elements_map[other_id]
        current = (get_current_algo_mode_key(panel), deepcopy(panel.method_params_editor.get_params()),
                   tuple(getattr(item, "cv_run_id", "") for item in other.image_series))
        if ex.canvas.selection_subject.id != other_id or baseline != current:
            raise AssertionError("The background response modified B or stole selection")
        receipts = list(self.session.background_receipts.values())
        if len(receipts) != 1 or not receipts[0].accepted or receipts[0].element_id != original_id:
            raise AssertionError("The original A did not receive one accepted background result")
        original = ex.canvas.elements_map[original_id]
        new_runs = {str(getattr(item, "cv_run_id", "")) for item in original.image_series} - original_runs
        if new_runs != {receipts[0].run_id}:
            raise AssertionError("A's image series does not contain the accepted background run")
        completed = self.session.background_results.get(receipts[0].request_id)
        if completed is None or not completed.ok or completed.value is None:
            raise AssertionError("A's publication has no fresh owned processing request")
        expected_method = completed.value.request.mode
        self.session.window.showMinimized()
        ex.selector.raise_()
        ex.set_host(ex.selector)
        select = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if not select.isVisible() and advanced is not None and not advanced.isChecked():
            yield from ex.presentation.click(advanced)
        yield from ex.presentation.click(select)
        x, y, width, height = original_navigation.contract.roi
        yield from ex.presentation.click(ex.scene.view,
            position=lambda: ex.scene.point(x + width / 2, y + height / 2))
        yield ex.wait(lambda: ex.canvas.selection_subject.id == original_id
                      and get_current_algo_mode_key(panel) == expected_method,
                      "Возврат к A восстановил выбранную агентом операцию", 15)
        ex.final_evidence["background_cv_navigation"] = {
            "original_element": original_id, "other_element": other_id,
            "other_editor_unchanged": True, "selection_preserved": True,
            "original_run_id": receipts[0].run_id, "returned_to_original": True,
            "model_invocations": 0, "transport": "gated_recorded_response",
        }
        ex.screenshot("background-return-to-a")
