"""The normal LLM settings page: setup affordances and local model choices."""

from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import traceback
from uuid import uuid4

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGroupBox, QLineEdit

from .execution import ScenarioExecution
from .journal import StepJournal
from .llm_settings_evidence import control_state, model_index
from .reports import write_document


SCENARIO_ID = "app.llm-settings.ux"


def require_disposable_settings(context):
    app = QApplication.instance()
    settings = context.application.settings_manager
    config = os.environ.get("SCREPH_CONFIG_DIR", "")
    path = getattr(settings, "settings_path", None)
    if (app is None or app.property("screph.test_mode") is not True or not config or path is None
            or not Path(path).resolve().is_relative_to(Path(config).resolve())
            or context.application.main_window.settings_manager is not settings):
        raise RuntimeError("LLM settings UX requires the managed Lab's disposable settings owner")
    return settings


class LLMSettingsUXExecution(ScenarioExecution):
    def __init__(self, context, parent=None, *, parameters=None):
        super().__init__(parent)
        self.context = context
        self.parameters = parameters or {}
        self.output = context.workspace_root / "llm-settings-ux" / uuid4().hex[:8]
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self.cleanup = ExitStack()
        self.journal = StepJournal(self.output, scenario_id=SCENARIO_ID, parameters=self.parameters)
        self.records = []
        self.done = False
        self.flow = None
        self.window = self.page = None
        self.baseline = {}
        self.settings_restored = None

    def start(self):
        try:
            self.settings = require_disposable_settings(self.context)
            self.output.mkdir(parents=True, exist_ok=False)
            self.window = self.context.application.main_window
            self.flow = self._journey()
            self.timer.start(0)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def cancel(self):
        self._finish("LLM settings UX cancelled")

    def _advance(self):
        if self.done:
            return
        try:
            delay = next(self.flow)
        except StopIteration:
            self._finish()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())
        else:
            self.timer.start(delay)

    def _check(self, action, expected, actual, *, matches):
        self.journal.check(action, expected, actual, matches=matches, screenshot=self._screenshot)
        self.progress.emit(min(95, len(self.journal.steps) * 4), action)

    def _screenshot(self, name):
        if self.window is None:
            return ""
        path = self.output / (name + ".png")
        if not self.window.grab().save(str(path)):
            raise RuntimeError("Could not capture the live LLM settings window")
        return str(path)

    def _capture(self, stage, controls):
        row = {
            "stage": stage,
            "window_size": list(self.window.size().toTuple()),
            "page_class": type(self.page).__name__,
            "controls": {name: control_state(widget, self.window, self.page.scroll_area.viewport())
                         for name, widget in controls.items()},
            "screenshot": self._screenshot(stage),
        }
        self.records.append(row)
        write_document(self.output / "geometry-state.json", {"scenario_id": SCENARIO_ID, "stages": self.records})

    def _click(self, widget):
        self.page.scroll_area.ensureWidgetVisible(widget, 0, 16)
        if not widget.isVisible() or not widget.isEnabled():
            raise AssertionError("The requested LLM control is not operable: " + widget.objectName())
        position = QPoint(12, 12) if isinstance(widget, QGroupBox) and widget.isCheckable() else widget.rect().center()
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position)

    def _choose_model(self, combo, profile_id, model_id):
        self._choose_index(combo, model_index(combo, profile_id, model_id))

    def _choose_index(self, combo, index):
        if index < 0:
            raise AssertionError("The requested choice is absent from the LLM selector")
        self.page.scroll_area.ensureWidgetVisible(combo, 0, 16)
        combo.showPopup()
        view = combo.view()
        target = combo.model().index(index, 0)
        view.scrollTo(target)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(target).center())

    @staticmethod
    def _fill(edit, value):
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, value)

    def _roles(self):
        return {role: {field: self.settings.get_setting(f"llm.roles.{role}.{field}")
                       for field in ("profile_id", "model_id")}
                for role in self.page._task_model_combos}

    def _restore_settings(self):
        for key, value in self.baseline.items():
            if self.settings.set_setting(key, deepcopy(value)) is False:
                raise RuntimeError("Cannot restore the disposable LLM setting: " + key)
        if self.page is not None:
            self.page.refresh_from_external_config()
        if any(self.settings.get_setting(key) != value for key, value in self.baseline.items()):
            raise AssertionError("LLM settings were not restored")
        self.settings_restored = True

    def _journey(self):
        main = self.window
        self.baseline = {key: deepcopy(self.settings.get_setting(key))
                         for key in ("llm.profiles", "llm.roles", "runtime_dependencies.components")}
        visible, geometry, state, row = main.isVisible(), main.saveGeometry(), main.windowState(), main.nav_list.currentRow()
        self.cleanup.callback(main.setVisible, visible)
        self.cleanup.callback(main.restoreGeometry, geometry)
        self.cleanup.callback(main.setWindowState, state)
        self.cleanup.callback(main.nav_list.setCurrentRow, row)
        self.cleanup.callback(self._restore_settings)
        # A selected account may refresh automatically when its card is shown.
        # Use the real disabled runtime policy in disposable settings so this
        # UI-only journey cannot accidentally perform that external operation.
        from runtime.dependencies.service import RuntimeDependencyService

        policy = RuntimeDependencyService(settings_manager=self.settings).load_policy()
        policy["codex.runtime"].update(enabled=False, selected_source="skip")
        if self.settings.set_setting("runtime_dependencies.components", policy) is False:
            raise RuntimeError("Cannot isolate the Codex account from external refresh")
        main.showNormal()
        page_index = next(i for i, spec in enumerate(main._page_specs) if spec["attr"] == "llm_settings_tab")
        item = next(item for item, index in main._nav_items if index == page_index)
        main.nav_list.scrollToItem(item)
        QTest.mouseClick(main.nav_list.viewport(), Qt.MouseButton.LeftButton,
                         pos=main.nav_list.visualItemRect(item).center())
        yield 250
        self.page = page = main.llm_settings_tab
        self._check("Real LLM page selected", "MainWindow-owned LLM page", type(main.pages.currentWidget()).__name__,
                    matches=main.pages.currentWidget() is page and page.settings_manager is self.settings)
        self.runtime_evidence = {
            "selected_source": "skip", "enabled": False,
            "reason": "Prevent automatic account refresh while inspecting the real UI",
            "binary_missing_claimed": False,
        }
        for group in (page.advanced_group, page.task_models_group):
            self.cleanup.callback(group.setChecked, group.isChecked())
        scroll = page.scroll_area.verticalScrollBar()
        self.cleanup.callback(scroll.setValue, scroll.value())
        runtime = page.chatgpt_card.runtime_card
        self.cleanup.callback(runtime.advanced_toggle.setChecked, runtime.advanced_toggle.isChecked())
        self._check("Codex optional details start collapsed", "runtime, execution and account-profile details hidden",
                    {"runtime": runtime.advanced.isHidden(),
                     "execution": page.chatgpt_card.execution_options.isHidden(),
                     "account_profile": page.chatgpt_card.account.profile_card.isHidden()},
                    matches=runtime.advanced.isHidden() and page.chatgpt_card.execution_options.isHidden()
                    and page.chatgpt_card.account.profile_card.isHidden())
        primary = {"download": runtime.install_button, "source": runtime.source, "browse": runtime.browse_button}
        for width, height in ((900, 650), (1280, 900)):
            main.resize(width, height)
            page.scroll_area.ensureWidgetVisible(runtime.install_button, 0, 16)
            yield 180
            self._check("Codex primary controls visible " + str(width), "download/source/browse outside advanced",
                        {name: widget.isVisible() for name, widget in primary.items()},
                        matches=all(widget.isVisible() and not runtime.advanced.isAncestorOf(widget)
                                    for widget in primary.values()) and not runtime.advanced.isVisible())
            self._capture("codex-primary-" + str(width), primary)

        provider_evidence = {}
        for connection_id, provider in page._connection_rows.items():
            page.scroll_area.ensureWidgetVisible(provider.api_key_edit, 0, 16)
            yield 100
            key = provider.api_key_edit
            provider_evidence[connection_id] = {
                "label": provider.name_label.text(), "key_placeholder": key.placeholderText(),
                "key_accessible_name": key.accessibleName(), "key_masked": key.echoMode() == QLineEdit.EchoMode.Password,
                "manual_model_action": getattr(provider, "edit_model_btn", None) is not None,
            }
            self._check("Provider setup affordance " + connection_id, "label and masked, named key field",
                        provider_evidence[connection_id], matches=bool(provider.name_label.text() and key.placeholderText()
                            and key.accessibleName()) and key.echoMode() == QLineEdit.EchoMode.Password)
        self._capture("provider-setup", {"providers": page.providers_group})
        local = page._connection_rows["custom_openai_compat"]
        self._click(local.edit_model_btn)
        yield 150
        self._check("Local endpoint model action opens the existing profile editor", "visible model field without request",
                    {"visible": page.profile_model_edit.isVisible(), "base_url": page.profile_api_base_edit.text()},
                    matches=page.profile_model_edit.isVisible() and page.advanced_group.isChecked())
        self._capture("manual-profile-editor", {"model": page.profile_model_edit, "endpoint": page.profile_api_base_edit})

        token = uuid4().hex[:8]
        profiles = [("lab-llm-ux-a-" + token, "lab-vision-primary"), ("lab-llm-ux-b-" + token, "lab-vision-secondary")]
        for profile_id, model in profiles:
            self._click(page.new_profile_btn)
            self._choose_index(page.profile_kind_combo, page.profile_kind_combo.findData("direct"))
            for edit, text in ((page.profile_label_edit, profile_id), (page.profile_model_edit, model),
                               (page.profile_api_base_edit, "http://127.0.0.1:9/v1"), (page.profile_id_edit, profile_id)):
                page.scroll_area.ensureWidgetVisible(edit, 0, 16)
                self._fill(edit, text)
            self._click(page.save_profile_btn)
            yield 120
            saved = page.profile_service.get_profile(profile_id)
            self._check("Profile saved through real fields " + model, "direct localhost profile without an API key",
                        {"model": saved.model, "kind": saved.kind, "api_base": saved.api_base},
                        matches=saved.model == model and saved.kind == "direct"
                        and saved.api_base == "http://127.0.0.1:9/v1"
                        and not page.profile_service.get_api_key(profile_id))
        before = self._roles()
        profile_id, model = profiles[1]
        self._choose_model(page.common_model_combo, profile_id, model)
        yield 100
        self._check("Common model selection is a pending draft", "pending without role changes",
                    page.common_model_status_label.property("selectionState"),
                    matches=page.common_model_status_label.property("selectionState") == "pending" and self._roles() == before)
        page.refresh_from_external_config()
        yield 100
        self._check("Refresh preserves the pending common model", model, page.common_model_combo.currentData(),
                    matches=page.common_model_combo.currentData().get("model_id") == model
                    and page.common_model_status_label.property("selectionState") == "pending")
        self._capture("common-pending", {"common": page.common_model_combo, "apply": page.apply_common_model_btn,
                                         "status": page.common_model_status_label})
        self._click(page.apply_common_model_btn)
        yield 120
        expected = {role: {"profile_id": profile_id, "model_id": model} for role in page._task_model_combos}
        self._check("Apply assigns the common model to every role", expected, self._roles(), matches=self._roles() == expected)
        self._capture("common-applied", {"common": page.common_model_combo, "status": page.common_model_status_label})
        if not page.task_models_group.isChecked():
            self._click(page.task_models_group)
        override_profile, override_model = profiles[0]
        self._choose_model(page._task_model_combos["agent"], override_profile, override_model)
        yield 100
        expected["agent"] = {"profile_id": override_profile, "model_id": override_model}
        page.refresh_from_external_config()
        yield 100
        self._check("Per-role override survives refresh", expected, self._roles(), matches=self._roles() == expected)
        self._check("Mixed common-model state is visible", "mixed", page.common_model_status_label.property("selectionState"),
                    matches=page.common_model_status_label.property("selectionState") == "mixed")
        stored = json.loads(Path(self.settings.settings_path).read_text(encoding="utf-8"))["llm"]["roles"]
        self._check("Saved role choices match visible selections", expected, stored,
                    matches=all(stored.get(role) == selection for role, selection in expected.items()))
        page.scroll_area.ensureWidgetVisible(page._task_model_combos["agent"], 0, 16)
        yield 100
        self._capture("role-override-refreshed", {"common": page.common_model_combo, "agent": page._task_model_combos["agent"],
                                                 "status": page.common_model_status_label})
        self.provider_evidence = provider_evidence

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        if error and self.window is not None:
            try:
                self._screenshot("failure")
            except Exception as capture_error:
                details += "\nScreenshot: " + str(capture_error)
        try:
            if self.flow is not None:
                self.flow.close()
            self.cleanup.close()
        except Exception as cleanup_error:
            self.context.session_tainted = True
            error = (error + "; cleanup failed: " + str(cleanup_error)).lstrip("; ")
            details += "\n" + traceback.format_exc()
        if self.output.exists():
            evidence = {"scenario_id": SCENARIO_ID, "stages": self.records,
                        "providers": getattr(self, "provider_evidence", {}), "restored": self.settings_restored,
                        "runtime_policy_during_scenario": getattr(self, "runtime_evidence", {}),
                        "requested_external_operations": [],
                        "qualification": "UI and disposable settings; no access verification or installation"}
            write_document(self.output / "geometry-state.json", evidence)
            steps = self.journal.save()
        else:
            evidence, steps = {}, ""
        if error:
            if self.output.exists():
                details += "\nLLM UX evidence: " + str(self.output / "geometry-state.json")
            self.failed.emit(error, details)
        else:
            self.completed.emit({**evidence, "evidence_path": str(self.output / "geometry-state.json"), "steps_path": steps})
