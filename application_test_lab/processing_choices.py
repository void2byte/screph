"""Presentation gestures for the operation picker and processing view tabs."""
from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE, get_current_algo_ui_mode, get_current_single_method_key,
)

from .demo_choices import choose_combo
from .demo_gestures import click_widget


def choose_method(presenter, panel, key, *, move):
    # An existing selected block requests replacement. Starting a new single
    # operation explicitly leaves the current scheme through the visible list.
    if get_current_algo_ui_mode(panel) in ("pipeline_linear", "pipeline_graph"):
        yield from choose_combo(presenter, panel.single_method_box, "no_processing", move=move,
                                role=MODE_KEY_ROLE,
                                accepted=lambda: get_current_algo_ui_mode(panel) == "no_processing")
    # The picker paints a mode summary while retaining the remembered method.
    # Its current row alone therefore cannot prove that processing was disabled.
    yield from choose_combo(presenter, panel.single_method_box, key, move=move, role=MODE_KEY_ROLE,
        accepted=lambda: get_current_algo_ui_mode(panel) == "no_processing" if key == "no_processing"
        else get_current_algo_ui_mode(panel) == "single_method" and get_current_single_method_key(panel) == key)


def add_method(presenter, panel, key, *, move, keep_open=False):
    workspace = panel.pipeline_editor
    before = len(workspace.get_spec().steps)
    single = get_current_algo_ui_mode(panel) == "single_method"
    yield from choose_combo(presenter, panel.single_method_box, key, move=move,
                            role=MODE_KEY_ROLE, add=True, keep_open=keep_open,
                            accepted=lambda: len(workspace.get_spec().steps) == before + 1
                            if not single else len(workspace.get_spec().steps) == 2)


def choose_view(presenter, panel, key, *, move):
    if key not in ("pipeline_linear", "pipeline_graph"):
        raise ValueError(f"Unknown processing view: {key}")
    mode = get_current_algo_ui_mode(panel)
    if key == "pipeline_linear" and mode in ("no_processing", "single_method"):
        if mode == "no_processing":
            yield from choose_method(presenter, panel, "Edges", move=move)
        yield from add_method(presenter, panel, "Edges", move=move)
    elif key == "pipeline_graph" and mode == "no_processing":
        yield from choose_method(presenter, panel, "Edges", move=move)
    tabs = panel.processing_view_tabs
    index = 0 if key == "pipeline_linear" else 1
    if not tabs.isTabEnabled(index):
        raise RuntimeError("The graph cannot be displayed as a linear chain")
    yield from click_widget(presenter, tabs, move=move, position=lambda: tabs.tabRect(index).center())
    if get_current_algo_ui_mode(panel) != key:
        raise AssertionError(f"Processing view did not change to {key}")
