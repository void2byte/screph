"""Owner settings for what follows a finished frame geometry edit.

The listed actions are applied at once; ``confirm`` additionally shows the
confirmation dialog, where they are only the initial choice.
"""

GEOMETRY_CHANGE_DEFAULTS = {
    "confirm": False,
    "refresh_cv": True,
    "reset_video": False,
    "refresh_mode_workspaces": True,
}

GEOMETRY_CHANGE_CONFIRM_KEY = "selector.geometry_change.confirm"

GEOMETRY_CHANGE_TARGETS = {
    "cv": "refresh_cv",
    "video_cv": "reset_video",
    "mode_workspaces": "refresh_mode_workspaces",
}


def geometry_change_confirmation_enabled(settings_manager=None) -> bool:
    if settings_manager is None:
        return GEOMETRY_CHANGE_DEFAULTS["confirm"]
    return bool(
        settings_manager.get_setting(
            GEOMETRY_CHANGE_CONFIRM_KEY,
            GEOMETRY_CHANGE_DEFAULTS["confirm"],
            expected_type=bool,
        )
    )


def geometry_change_refresh_defaults(settings_manager=None) -> dict[str, bool]:
    return {
        target: (
            settings_manager.get_setting(
                f"selector.geometry_change.{name}",
                GEOMETRY_CHANGE_DEFAULTS[name],
                expected_type=bool,
            ) if settings_manager is not None else GEOMETRY_CHANGE_DEFAULTS[name]
        )
        for target, name in GEOMETRY_CHANGE_TARGETS.items()
    }
