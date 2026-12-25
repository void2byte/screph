"""Inspect real settings without clicking sign-in, save, probe or install actions."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QWidget
from shiboken6 import isValid

from ..program_overview.navigation import OverviewNavigation
from ..journeys.base import PrerequisiteUnavailable
from .content import SCENES


class SetupNavigation(OverviewNavigation):
    _SURFACES = tuple(scene.surface for scene in SCENES)

    # One exact control per connection scene; no late jump before its voice starts.
    _CODEX_TARGETS = {
        "model_account": ("source",),
        "codex_find": ("runtime_card", "search_button"),
        "codex_path": ("runtime_card", "browse_button"),
        "codex_install": ("runtime_card", "install_button"),
        "codex_account": ("source",),
        "codex_interface": ("desktop_ui",),
    }
    _CONNECTION_TARGETS = {
        "api_keys": ("openai", "api_key_edit"),
        "api_endpoint": ("custom_openai_compat", "endpoint_edit"),
        "api_budget": ("openrouter", "name_label"),
        "local_models": ("ollama", "endpoint_edit"),
    }
    _PROFILE_TARGETS = {
        "api_profile": "profile_model_edit",
        "api_profile_key": "profile_api_key_edit",
        "api_check": "check_profile_btn",
    }
    _PAGES = {
        "components": ("runtime_dependencies_tab", "dependencies_table"),
        "account": ("account_page", "auth_button"),
        "model_roles": ("llm_settings_tab", "task_models_group"),
        "usage": ("llm_settings_tab", "usage_group"),
        "yolo_storage": ("yolo_models_tab", "main_group"),
        "yolo_tasks": ("yolo_models_tab", "active_segment_combo"),
        "agent_model": ("llm_settings_tab", "agent_task_model_combo"),
        "code_model": ("llm_settings_tab", "codegen_task_model_combo"),
        "code_workspace": ("ide_interaction_tab", "code_mode_combo"),
        "voice": ("voice_recognition_tab", "recognizer_type_combo"),
        "readiness": ("runtime_dependencies_tab", "summary_group"),
    }

    def __init__(self, ex):
        self._expansion_state = {}
        self._echo_modes = {}
        self._preparing = False
        self._prepared_surface = None
        self._prepared_targets = []
        self._popup_combo = None
        super().__init__(ex)

    def prepare(self, surface):
        """Expose and settle the page before starting this scene's narration."""
        self._prepared_surface = surface
        self._prepared_targets = []
        self._preparing = True
        try:
            yield from self.show(surface)
        finally:
            self._preparing = False
        if not self._prepared_targets:
            raise RuntimeError(f"Setup scene has no visible control: {surface}")
        yield self.ex.wait(self._prepared_host_is_current,
                           f"Окно настроек активно для сцены {surface}", 8)
        yield self.ex.settle(self.ex.presentation.timing.feedback)
        if not self._prepared_host_is_current():
            raise RuntimeError(f"Окно настроек сменилось до начала озвучки: {surface}")

    def _prepared_host_is_current(self):
        host = getattr(self.ex, "host", None)
        if not isinstance(host, QWidget) or not isValid(host) or not host.isVisible() or host.isMinimized():
            return False
        expected = host.window()
        if any(not isValid(target) or not target.isVisible() or target.window() is not expected
               for target in self._prepared_targets):
            return False
        # Mirror the observation owner: absent managed activation falls back to
        # the expected host, whereas another active Qt window must settle first.
        active = QApplication.activeModalWidget() or QApplication.activeWindow()
        return active is None or active is expected

    def present(self, surface):
        """Visit narrated controls without changing their selected values."""
        if surface != self._prepared_surface:
            raise RuntimeError(f"Setup scene was not prepared: {surface}")
        evidence = []
        for target in self._prepared_targets:
            allow_disabled = not target.isEnabled()
            yield from super()._point(target, allow_disabled=allow_disabled)
            action = {"target": target.objectName() or type(target).__name__, "action": "point"}
            if surface == "voice_provider":
                action["enabled"] = target.isEnabled()
            if isinstance(target, QComboBox):
                action.update(enabled=target.isEnabled(), options=target.count(),
                              selectable_options=sum(
                                  bool(target.model().index(index, target.modelColumn(),
                                                           target.rootModelIndex()).flags()
                                       & Qt.ItemFlag.ItemIsEnabled)
                                  for index in range(target.count())))
            evidence.append(action)
            if (isinstance(target, QComboBox) and target.isEnabled() and target.count()
                    and surface in {"model_account", "model_roles", "agent_model",
                                    "code_model", "voice", "yolo_tasks", "cv_model"}):
                yield from self._show_combo_options(target)
                evidence.append({"target": target.objectName(), "action": "options_previewed",
                                 "options": target.count()})
        return evidence

    def _point(self, widget, *, allow_disabled=False):
        if not getattr(self, "_preparing", False):
            yield from super()._point(widget, allow_disabled=allow_disabled)
            return
        if not widget.isVisible():
            raise RuntimeError(f"Setup control is hidden: {self._prepared_surface}; "
                               f"{widget.objectName() or type(widget).__name__}")
        self._prepared_targets.append(widget)

    def _show_combo_options(self, combo):
        selected_index = combo.currentIndex()
        self._popup_combo = combo
        try:
            # Alt+Down is the real combo opening gesture. Unlike clicking the
            # text area, its release does not land in the newly opened popup
            # or merely focus an editable control. No model is selected.
            yield from self.ex.presentation.key(
                combo, Qt.Key.Key_Down, modifiers=Qt.KeyboardModifier.AltModifier)
            if not combo.view().isVisible():
                raise RuntimeError(f"Setup choices did not open: {combo.objectName()}; "
                                   f"enabled={combo.isEnabled()}, options={combo.count()}, "
                                   f"editable={combo.isEditable()}")
            # Keep the native popup wrapper alive while keyboard focus moves.
            # A temporary window() wrapper can invalidate its QListView on
            # affected PySide versions before Escape is delivered.
            view = combo.view()
            popup = view.window()
            yield self.ex.settle(self.ex.presentation.timing.region_dwell)
            yield from self.ex.presentation.key(view, Qt.Key.Key_Escape)
            if view.isVisible() or popup.isVisible():
                raise RuntimeError(f"Setup choices did not close: {combo.objectName()}")
            if combo.currentIndex() != selected_index:
                raise RuntimeError(f"Setup preview changed the selected choice: {combo.objectName()}")
        finally:
            if isValid(combo):
                combo.hidePopup()
            self._popup_combo = None

    def show(self, surface):
        if surface not in self._SURFACES:
            raise ValueError(f"Unknown setup surface: {surface}")
        if surface == "voice_provider":
            # The narration starts on Canvas, where both voice destinations live.
            yield from self._show_voice()
            panel = self.selector.tools_panel
            yield from self._point(panel.voice_annotate_btn, allow_disabled=True)
            yield from self._point(panel.agent_voice_task_btn, allow_disabled=True)
            return
        if surface in self._CODEX_TARGETS or surface in self._CONNECTION_TARGETS or surface in self._PROFILE_TARGETS:
            yield from self._show_connection(surface)
            return
        if surface in self._PAGES:
            attr, target = self._PAGES[surface]
            page = self._page(attr)
            if surface == "account":
                page.open_section("profile")
                page = page.account_widget
            widget = getattr(page, target, None)
            if not isinstance(widget, QWidget):
                raise PrerequisiteUnavailable(f"Настройка недоступна: {surface}")
            if surface != "model_roles":
                yield from self._point(widget)
            if surface == "yolo_tasks":
                yield from self._point(page.active_detect_combo)
                yield from self._point(page.active_pose_combo)
            if surface == "model_roles":
                visible_models = []
                for name in ("agent_task_model_combo", "cv_task_model_combo",
                             "codegen_task_model_combo"):
                    model = getattr(page, name, None)
                    if isinstance(model, QComboBox) and model.isVisible() and model.isEnabled():
                        visible_models.append(model)
                        yield from self._point(model)
                if not visible_models:
                    raise PrerequisiteUnavailable("Назначение моделей по задачам недоступно")
            return
        if surface == "cv_work":
            yield from self._show_workspace()
            yield from self._show_processing()
            # These are the controls named by the lesson. The mode selector
            # alone does not show which pixels are processed or where to run.
            panel = self.selector.cv_panel_widget
            yield from self._point(panel.single_method_box)
            yield from self._point(panel.apply_to_full_image_chk)
            yield from self._point(panel.apply_now_btn)
            return
        page = self._page("cv_settings_tab")
        if surface in {"sam", "omniparser"}:
            child = page.select_settings_subpage("models_tab" if surface == "sam" else "omniparser_tab")
            if child is None:
                raise PrerequisiteUnavailable(f"Модуль моделей недоступен: {surface}")
            target = getattr(child, "sam_storage_group" if surface == "sam" else "models_group", None)
            if not isinstance(target, QWidget):
                raise PrerequisiteUnavailable(f"Настройка моделей недоступна: {surface}")
            # Lazy settings pages are inserted into an already visible tab.
            # Qt queues their show/polish after addWidget; wait for that real
            # page instead of treating its initial hidden state as readiness.
            yield self.ex.wait(
                lambda: isValid(child) and child.isVisible()
                and isValid(target) and target.isVisible(),
                f"Страница моделей появилась для сцены {surface}", 8,
            )
            self._remember_scrolls(child)
            yield from self._point(target)
            return
        page.main_tabs.setCurrentWidget(page.settings_tab)
        section = page._ocr_section if surface == "ocr" else page._autotune_section
        self._expansion_state.setdefault(section, ("expanded", section.is_expanded()))
        section.set_expanded(True)
        yield from self._point(page.ocr_tesseract_path_edit if surface == "ocr" else page.cv_llm_provider_combo)
        if surface == "cv_model":
            yield from self._point(page.cv_llm_model_combo)

    def _expand(self, widget):
        self._expansion_state.setdefault(widget, ("checked", widget.isChecked()))
        widget.setChecked(True)

    def _show_connection(self, surface):
        page = self._page("llm_settings_tab")
        if surface in self._CODEX_TARGETS:
            card = page.chatgpt_card
            # The real card starts bounded discovery on show. Do not start a
            # second probe; let its completion settle the layout before expansion.
            yield self.ex.wait(
                lambda: not card.runtime_card.controller.jobs.is_running,
                "Завершён текущий поиск или подготовка Codex", 65,
            )
            if surface in {"codex_path", "codex_install"}:
                self._expand(card.runtime_card.advanced_toggle)
            path = self._CODEX_TARGETS[surface]
            target = card
            for attr in path:
                target = getattr(target, attr, None)
            target_name = "chatgpt_card." + ".".join(path)
        elif surface in self._CONNECTION_TARGETS:
            connection_id, attr = self._CONNECTION_TARGETS[surface]
            row = page._connection_rows.get(connection_id)
            target = getattr(row, attr, None)
            target_name = f"connections.{connection_id}.{attr}"
        else:
            self._expand(page.advanced_group)
            if surface == "api_check":
                yield self.ex.wait(
                    lambda: not page._access_jobs.is_running,
                    "Завершена текущая проверка подключения", 65,
                )
            target_name = self._PROFILE_TARGETS[surface]
            target = getattr(page, target_name, None)
        if not isinstance(target, QWidget) or not target.isEnabled():
            # Do not redirect a disabled field's explanation to a large ancestor.
            raise PrerequisiteUnavailable(f"Элемент настроек недоступен: {target_name}")
        yield from self._point(target)
        if surface == "codex_account" and card.account.isVisible():
            account = card.account
            # The account route is already selected by the user. Show its
            # actual status and available controls without initiating login or refresh.
            for control in (account.status_label, account.login_button,
                            account.device_button, account.refresh_button,
                            account.limits_label):
                if control.isVisible() and control.isEnabled() and (
                        control is not account.limits_label or control.text().strip()):
                    yield from self._point(control)
        self.ex.final_evidence.setdefault("setup_control_targets", []).append({
            "surface": surface, "target": target_name,
        })

    def _mask_secret_controls(self, page):
        secret_edits = set()
        # Basic provider rows are plain objects inside a dict, not QObject children.
        for row in getattr(page, "_connection_rows", {}).values():
            edit = getattr(row, "api_key_edit", None)
            if isinstance(edit, QLineEdit):
                secret_edits.add(edit)
        for owner in [page, *page.findChildren(QWidget)]:
            for name, value in vars(owner).items():
                if isinstance(value, QLineEdit) and any(part in name.lower() for part in ("key", "password", "token")):
                    secret_edits.add(value)
        for edit in page.findChildren(QLineEdit):
            if edit in secret_edits or edit.echoMode() != QLineEdit.EchoMode.Normal:
                self._echo_modes.setdefault(edit, edit.echoMode())
                edit.setEchoMode(QLineEdit.EchoMode.Password)

    def _page(self, attr):
        page = self._open_main_page(attr)
        self._mask_secret_controls(page)
        self._maximize_host(self.main_window)
        if attr == "voice_recognition_tab":
            page.setCurrentWidget(self.main_window.voice_recognition_settings)
            return self.main_window.voice_recognition_settings
        return page

    def close(self):
        if self._popup_combo is not None and isValid(self._popup_combo):
            self._popup_combo.hidePopup()
        self._popup_combo = None
        for widget, (kind, value) in self._expansion_state.items():
            if isValid(widget):
                if kind == "checked":
                    widget.setChecked(value)
                else:
                    widget.set_expanded(value)
        for edit, mode in self._echo_modes.items():
            if isValid(edit):
                edit.setEchoMode(mode)
        super().close()
