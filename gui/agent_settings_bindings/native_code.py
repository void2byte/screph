"""Native Code connection preferences; no account, process or connection actions."""

from settings_modules.control_bindings import ControlBinding, control, validate_control


def bind_native_card(card, model_picker=None):
    profile = card.account.profile_card

    def project_profile(value):
        profile.mode.setCurrentIndex(profile.mode.findData(value["mode"]))
        profile.home.setText(value["home"])
        profile._update_draft()

    def validate_profile(value):
        validate_control(profile.mode, value["mode"])

    controls = {
        "codex_agent.source": control(card.source),
        "codex_agent.use_desktop_ui": control(card.desktop_ui),
        "codex_agent.opencodex.mode": control(card.opencodex.mode),
        "codex_agent.opencodex.base_url": control(card.opencodex.endpoint),
        "codex_agent.account_profile": (
            profile._choice,
            project_profile,
            profile,
            validate_profile,
        ),
    }
    if model_picker is not None:
        controls["codex_cli.model"] = (
            lambda: (
                model_picker.currentData()
                if model_picker.currentIndex() >= 0
                and model_picker.currentText()
                == model_picker.itemText(model_picker.currentIndex())
                else model_picker.currentText().strip()
            ),
            model_picker.setEditText,
            model_picker,
            lambda _: None,
        )

    def project(_):
        source = card.source.currentData()
        card.account.setVisible(source == "chatgpt")
        card._expand(source == "opencodex")
        if model_picker is not None:
            model_picker.setEnabled(not card.desktop_ui.isChecked())

    return ControlBinding(card, controls, after_sync=project)
