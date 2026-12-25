"""Mode-scoped single-method catalog projection for CV panel selectors."""

from __future__ import annotations

import logging
from PySide6.QtCore import QCoreApplication

from screen_selector.cv.methods.core.presentation_policy import (
    validate_presentation_method,
)
from screen_selector.cv.methods.core.registry import get_all_methods
from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    MODE_KEY_ROLE,
    UI_MODE_NO_PROCESSING,
    UI_MODE_SINGLE_METHOD,
    get_current_algo_ui_mode,
    get_current_single_method_key,
    populate_single_method_box,
    set_current_algo_ui_mode,
)
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel


def method_title(method) -> str:
    """The name of a method in the lists of the CV panel."""
    translated = {
        "PythonCode": QCoreApplication.translate("CustomCVMethod", "Код Python"),
        "AIRequest": QCoreApplication.translate("CustomCVMethod", "Запрос к ИИ"),
        "Depth": QCoreApplication.translate("DepthCVMethod", "Карта глубины"),
    }
    return translated.get(method.name) or str(method.display_name or method.name)


def available_single_method_entries(
    panel: object,
    *,
    presentation: bool | None = None,
) -> tuple[tuple[str, str, str], ...]:
    """Project UI-capable registry methods into category/label/key entries."""

    if presentation is None:
        role = getattr(getattr(panel, "execution_context", None), "role", None)
        presentation = role is CVPanelRole.PRESENTATION_FULL_IMAGE

    if presentation:
        context = getattr(panel, "execution_context", None)
        catalog_mode = str(getattr(context, "method_catalog_mode", "") or "")
        if not catalog_mode:
            raise RuntimeError(
                "Presentation CV context does not declare its method catalog mode."
            )
    cv_mode = cv_method_catalog_mode_for_panel(
        panel,
        context="CVSingleMethodCatalog",
    )
    if cv_mode is None:
        return ()

    from screen_selector.cv.extension_policy import step_admission

    methods = tuple(get_all_methods(cv_mode=cv_mode))
    allows_step = step_admission(panel)
    entries: list[tuple[str, str, str]] = []
    for method in methods:
        # The admission check is the cheaper one and rejects without a descriptor.
        if not allows_step(method.step_type):
            continue
        descriptor = method.get_descriptor()
        if not descriptor.supports_ui or descriptor.pipeline_only:
            continue
        if presentation and not validate_presentation_method(
            descriptor,
            as_root=True,
        ).allowed:
            continue
        entries.append(
            (
                str(descriptor.category or "general"),
                method_title(method),
                str(method.name),
            )
        )
    if not presentation:
        from ..programmable.library import ProgrammableOperationLibrary
        from ..pipeline.artifact_repository import NamedPipelineRepositoryError
        try:
            presets = ProgrammableOperationLibrary().list_presets()
        except (ValueError, NamedPipelineRepositoryError, OSError) as exc:
            logging.getLogger(__name__).warning("Programmable operation library is unavailable: %s", exc)
            presets = ()
        for preset in presets:
            if preset.supports_single_image and allows_step(preset.operation_type):
                entries.append(("custom_saved", preset.title, preset.id))
    return tuple(entries)


def available_single_method_keys(
    panel: object,
    *,
    presentation: bool | None = None,
) -> tuple[str, ...]:
    return tuple(
        mode_key
        for _category, _label, mode_key in available_single_method_entries(
            panel,
            presentation=presentation,
        )
    )


def refresh_single_method_catalog(panel: object) -> None:
    """Rebuild a live panel selector after a program/CV mode transition."""
    from .depth_result import refresh_depth_result
    refresh_depth_result(panel)

    combo_box = getattr(panel, "single_method_box", None)
    if combo_box is None:
        raise RuntimeError("CV single-method selector is unavailable.")

    selected_method_key = get_current_single_method_key(panel)
    has_authored_selection = selected_method_key not in {ALGO_MODE_INVALID, UI_MODE_NO_PROCESSING}
    method_entries = available_single_method_entries(panel)
    allowed_method_keys = tuple(entry[2] for entry in method_entries)
    combo_box.blockSignals(True)
    try:
        populate_single_method_box(
            panel,
            combo_box,
            selected_method_key,
            method_entries=method_entries,
        )
        combo_box.setEnabled(
            bool(allowed_method_keys) or has_authored_selection
            or bool(getattr(combo_box, "allows_no_processing", False))
        )
    finally:
        combo_box.blockSignals(False)

    mode_box = getattr(panel, "mode_box", None)
    if mode_box is not None:
        single_index = mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
        if single_index >= 0:
            model_item = getattr(mode_box.model(), "item", lambda _index: None)(
                single_index
            )
            if model_item is not None:
                model_item.setEnabled(bool(allowed_method_keys) or has_authored_selection)
        if (
            not allowed_method_keys
            and selected_method_key == ALGO_MODE_INVALID
            and get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
        ):
            set_current_algo_ui_mode(
                panel,
                UI_MODE_NO_PROCESSING,
                emit_signal=True,
            )

    current_method_key = get_current_single_method_key(panel)
    editor = getattr(panel, "method_params_editor", None)
    if (get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
            and current_method_key in allowed_method_keys and editor is not None):
        # Selection history may have switched to "no processing" or a
        # pipeline. Rebuilding hidden single-method controls here reverses
        # that editor state and repeats on every subsequent Canvas selection.
        editor.set_mode(current_method_key)


__all__ = [
    "available_single_method_entries",
    "available_single_method_keys",
    "refresh_single_method_catalog",
]
