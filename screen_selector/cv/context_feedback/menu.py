"""«Сообщить …» in the menus of the steps and results which the CV panel of the main window shows."""

from screen_selector.cv.async_ops.run_journal import run_subject
from screen_selector.cv.pipeline.result_identity import ResultDisplay
from ui_common.agent_ui_hooks import add_message_action

from .displays import display_reference


def add_step_message(menu, panel, previews, name, step_ids):
    """``name`` is ``step_id`` or ``node_id``. The run that has failed in one of the steps goes with them."""
    if _is_main(panel):
        add_message_action(menu, panel, [{name: identity} for identity in step_ids]
                           + _failed_run(panel, previews.result_publication, step_ids))


def add_result_message(menu, widget):
    """About the result on ``widget`` or the run which has failed instead of giving one."""
    panel = widget
    while panel is not None and not _is_main(panel):
        panel = panel.parentWidget()
    if panel is None:
        return
    display = widget.result_display
    shown = isinstance(display, ResultDisplay)
    references = [display_reference(display)] if shown else []
    references += _failed_run(panel, display.publication if shown else None)
    if references:
        add_message_action(menu, panel, references)


def _is_main(panel):
    """Steps and results of other panels have no address."""
    return panel is not None and getattr(getattr(panel, "mw", None), "cv_panel_widget", None) is panel


def _failed_run(panel, shown, step_ids=("",)):
    """The run whose error the person sees, when it has failed in one of the steps or outside of them.

    ``shown`` is what the results beside the menu were published by: an experiment has its own runs.
    """
    if shown is not None and shown.run_kind != "cv_apply":
        return []
    published = getattr(panel, "_result_publication", None)
    element = run_subject(panel)["element_id"]

    def is_shown(run):
        # A run that has broken off publishes nothing, and schemes of several elements repeat the ids of steps.
        return run["source"]["element_id"] == element if published is None else run["run_id"] == published.run_id

    for identity in step_ids:
        try:
            runs = panel.context_ports.jobs.runs.recent(panel.mw, node_id=identity)
        except ValueError:  # the project has no identity yet
            return []
        run = next(filter(is_shown, runs), None)
        if run is not None and run["outcome"] == "error":
            step = run["problem_step"]
            if not identity or step is None or step["id"] in step_ids:
                return [{"run_id": run["run_id"]}]
    return []
