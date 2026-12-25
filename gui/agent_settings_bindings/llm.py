"""LLM routing and generation controls; secure credentials stay outside bindings."""

from PySide6.QtCore import QCoreApplication

from settings_modules.control_bindings import ControlBinding, control, validate_control


def bind_llm(page):
    attrs = {
        "cv.autotune.mode": "mode_combo",
        "cv.autotune.llm.delegate_algorithm_selection": "delegate_algorithm_checkbox",
        "cv.autotune.llm.include_full_image_context": "cv_include_full_context_checkbox",
        "cv.autotune.llm.use_global_generation_params": "global_generation_enabled_checkbox",
    }
    controls = {k: control(getattr(page, a)) for k, a in attrs.items()}
    controls["cv.autotune.llm.enabled"] = (
        lambda: page.mode_combo.currentData() != "heuristic",
        lambda _: None,
        page.mode_combo,
        lambda _: None,
    )
    for role, w in page._role_profile_combos.items():
        controls["llm.roles." + role + ".profile_id"] = control(w)
    for role, w in page._task_model_combos.items():

        def project_model(value, role=role, w=w):
            profile = page.settings_manager.get_setting(
                "llm.roles." + role + ".profile_id", ""
            )
            index = page._find_task_model_index(w, profile, value)
            if index < 0:
                w.addItem(
                    QCoreApplication.translate('LLMSettingsTab', '{model} · сохранённый выбор').format(model=value),
                    {"profile_id": profile, "model_id": value},
                )
                index = w.count() - 1
            w.setCurrentIndex(index)

        controls["llm.roles." + role + ".model_id"] = (
            lambda w=w: str((w.currentData() or {}).get("model_id") or ""),
            project_model,
            w,
            lambda _: None,
        )
    for key, check, spin in (
        (
            "temperature",
            "global_temperature_enabled_checkbox",
            "global_temperature_spin",
        ),
        ("max_tokens", "global_max_tokens_enabled_checkbox", "global_max_tokens_spin"),
    ):
        enabled = getattr(page, check)
        value = getattr(page, spin)

        def set_nullable(v, c=enabled, s=value):
            c.setChecked(v is not None)
            if v is not None:
                s.setValue(v)

        controls["cv.autotune.llm." + key] = (
            lambda c=enabled, s=value: s.value() if c.isChecked() else None,
            set_nullable,
            value,
            lambda v, s=value: None if v is None else validate_control(s, v),
        )
    prompt = page.custom_prompt_edit
    controls["cv.autotune.llm.custom_prompt"] = (
        lambda: prompt.toPlainText().strip() or None,
        lambda v: prompt.setPlainText(v or ""),
        prompt,
    )

    class RoutingBinding(ControlBinding):
        def validate_projection(self, patch):
            super().validate_projection(patch)
            from settings_modules.agent_settings import AgentSettingError

            generation_key = "cv.autotune.llm.use_global_generation_params"
            generation = patch.get(
                generation_key, page.global_generation_enabled_checkbox.isChecked()
            )
            generation_targets = (
                "cv.autotune.llm.temperature",
                "cv.autotune.llm.max_tokens",
            )
            if not generation and any(
                k in patch for k in (generation_key, *generation_targets)
            ):
                if any(
                    patch.get(k, page.settings_manager.get_setting(k, None)) is not None
                    for k in generation_targets
                ):
                    raise AgentSettingError("dependent_settings_required")
            for role in page._task_model_combos:
                profile_key = "llm.roles." + role + ".profile_id"
                model_key = "llm.roles." + role + ".model_id"
                if profile_key in patch and model_key not in patch:
                    current = self.values()[model_key]
                    stored = page.settings_manager.get_setting(model_key, "")
                    if current != self.baseline[model_key] and current != stored:
                        raise AgentSettingError("ui_draft_conflict")

    def project_roles(changed):
        roles = {k.split(".")[2] for k in changed if k.startswith("llm.roles.")}
        if not roles:
            return
        drafts = {
            r: w.currentData()
            for r, w in page._task_model_combos.items()
            if r not in roles
        }
        page._refresh_task_model_combos()
        for role, payload in drafts.items():
            widget = page._task_model_combos[role]
            index = page._find_task_model_index(
                widget,
                str((payload or {}).get("profile_id") or ""),
                str((payload or {}).get("model_id") or ""),
            )
            if index < 0:
                widget.addItem(QCoreApplication.translate('LLMSettingsTab', 'Локальный выбор'), payload)
                index = widget.count() - 1
            widget.setCurrentIndex(index)

    return RoutingBinding(page, controls, after_sync=project_roles)


class ProfileBinding(ControlBinding):
    """Project ordinary profile metadata without accessing the secret editor."""

    ATTRS = {
        "label": "profile_label_edit",
        "kind": "profile_kind_combo",
        "model": "profile_model_edit",
        "api_base": "profile_api_base_edit",
        "timeout_seconds": "profile_timeout_spin",
        "retry_count": "profile_retry_spin",
        "enabled": "profile_enabled_checkbox",
    }

    def __init__(self, page):
        self._selected_identity = page.profile_id_edit.text()
        super().__init__(
            page,
            {"llm.profiles": (self.current_profiles, self.project, page.profile_group)},
        )

    @staticmethod
    def normalized_profiles(values):
        from dataclasses import asdict
        from llm.core.profiles import _profile_from_payload

        result = {}
        for name, payload in values.items():
            value = asdict(_profile_from_payload(name, payload))
            value.pop("id")
            result[name] = value
        return result

    def normalize_projection(self, patch):
        return (
            {"llm.profiles": self.normalized_profiles(patch["llm.profiles"])}
            if "llm.profiles" in patch
            else {}
        )

    def stored_values(self):
        return {
            "llm.profiles": self.normalized_profiles(
                self.page.settings_manager.get_setting("llm.profiles", {})
            )
        }

    def current_profiles(self):
        from dataclasses import asdict

        values = self.stored_values()["llm.profiles"]
        selected = self.page.profile_combo.currentData()
        if selected and selected in values:
            current = asdict(self.page._current_profile())
            current.pop("id")
            values[selected] = current
        return values

    def validate_projection(self, patch):
        if "llm.profiles" not in patch:
            return
        from llm.core.profiles import _profile_from_payload
        from settings_modules.agent_settings import AgentSettingError
        from settings_modules.control_bindings import validate_control

        if (
            self.page.profile_id_edit.text() != self._selected_identity
            and self.page.profile_id_edit.text()
            != self.page.profile_combo.currentData()
        ):
            raise AgentSettingError("ui_draft_conflict")
        values = patch["llm.profiles"]
        if not isinstance(values, dict):
            raise AgentSettingError("profile_invalid")
        for name, payload in values.items():
            try:
                profile = _profile_from_payload(name, payload)
            except Exception:
                raise AgentSettingError("profile_invalid") from None
            if profile.kind not in ("direct", "proxy", "chatgpt"):
                raise AgentSettingError("profile_invalid")
            if (
                not 1 <= profile.timeout_seconds <= 3600
                or not 0 <= profile.retry_count <= 20
            ):
                raise AgentSettingError("ui_value_out_of_range")
        selected = self.page.profile_combo.currentData()
        if selected in values:
            payload = self.normalized_profiles(values)[selected]
            for field, attr in self.ATTRS.items():
                value = payload.get(field)
                if field == "api_base":
                    value = value or ""
                validate_control(getattr(self.page, attr), value)

    def project(self, values):
        values = self.normalized_profiles(values)
        page = self.page
        selected = page.profile_combo.currentData()
        page.profile_combo.clear()
        for name, value in values.items():
            if value.get("kind") != "chatgpt":
                page.profile_combo.addItem(str(value.get("label", name)), name)
        page.profile_combo.setCurrentIndex(page.profile_combo.findData(selected))
        if selected in values:
            page.profile_id_edit.setText(selected)
            self._selected_identity = selected
            for field, attr in self.ATTRS.items():
                value = values[selected].get(field)
                control(getattr(page, attr))[1](
                    value or "" if field == "api_base" else value
                )
        else:
            # A deleted profile becomes an explicit local draft; never reads or clears its secure key field.
            page.profile_combo.setCurrentIndex(-1)
        for role, combo in page._role_profile_combos.items():
            current = combo.currentData()
            combo.clear()
            combo.addItem(page.tr("Не назначен"), "")
            for name, value in values.items():
                if value.get("enabled", True):
                    combo.addItem(str(value.get("label", name)), name)
            index = combo.findData(current)
            if index < 0 and current:
                combo.addItem(str(current), current)
                index = combo.count() - 1
            combo.setCurrentIndex(max(0, index))
