"""Keep the processing settings of the selected region beside it on Canvas.

Values belong to the CV panel; which object they are for, to the selection. This owner
only decides whether the card is shown, where it stands and which edits came from the agent.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect, QTimer, Signal
from shiboken6 import isValid

from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
from screen_selector.cv.panel.processing_settings import (
    AGENT,
    ParameterEdit,
    ProcessingSettings,
    binding_title,
    value_text,
)
from screen_selector.selector.ui.canvas.cv_settings_card import CVSettingsCard
from screen_selector.selector.ui.canvas.widgets.cv_compute_prompt import element_region

SHOWN_SETTING_KEY = "selector.canvas.cv_settings_shown"


@dataclass(frozen=True, slots=True)
class CanvasFieldEdit:
    """One changed field, for whoever wants to act it out on Canvas."""

    rect: QRect  # in the coordinates of ``viewport``
    viewport: object  # the QWidget the card stands on
    edit: ParameterEdit  # step, parameter, value before and after, author
    before_text: str
    after_text: str
    element_id: str

    @property
    def field(self) -> tuple[str, str, str]:
        return self.element_id, self.edit.step_id, self.edit.name

    @property
    def by_agent(self) -> bool:
        return self.edit.author == AGENT


class CanvasCVSettings(QObject):
    field_edited = Signal(object)  # CanvasFieldEdit

    def __init__(self, main_window, panel, *, agent_acting):
        super().__init__(panel)
        self.mw = main_window
        self.panel = panel
        self.settings = ProcessingSettings(panel, agent_acting=agent_acting)
        self.card: CVSettingsCard | None = None
        self._shown = bool(main_window.settings_manager.get_setting(
            SHOWN_SETTING_KEY, False, expected_type=bool))
        self._element_id = ""
        self._dismissed_id = ""
        # Being set up right now, before its first calculation binds the processing to it.
        self._edited_id = ""
        self._step_id = ""
        self._agent_notes: dict[tuple[str, str], str] = {}
        self._captions: dict[str, tuple[dict, str]] = {}
        self._folded = False
        self._unfolded_over_image = False
        self._view = None
        self._follow = QTimer(self)
        self._follow.setSingleShot(True)
        self._follow.setInterval(0)
        self._follow.timeout.connect(self._place)
        self.settings.changed.connect(self._refresh)
        self.settings.edited.connect(self._on_edited)
        canvas = main_window.canvas_controller
        for signal in (
            canvas.selection_subject_changed,
            canvas.source_image_changed,
            main_window.canvas_workspace.active_pane_changed,
            panel.automatic_compute.submitted,
        ):
            panel.bind_external_signal(signal, self._subject_may_change)
        panel.automatic_compute.pending_changed.connect(self._on_pending)
        self.settings.set_watched(self._shown)

    # -- whether it is shown ---------------------------------------------

    @property
    def shown(self) -> bool:
        return self._shown

    def set_shown(self, shown: bool) -> None:
        if shown == self._shown:
            return
        self._shown = shown
        self._dismissed_id = ""
        self.mw.settings_manager.update_settings(
            {"selector": {"canvas": {"cv_settings_shown": shown}}})
        self.settings.set_watched(shown)
        if not shown:
            self._refresh()
        # Captions of the other set up regions follow the same choice.
        self.mw.canvas_controller.update_view()

    def caption(self, element) -> str:
        """What processes this object, for the line under its frame; "" while it is not shown.

        Every repaint of the frames asks; a changed binding is always a new object.
        """
        if not self._shown:
            return ""
        binding = element.properties["cv_compute_binding"]
        known = self._captions.get(element.id)
        if known is None or known[0] is not binding:
            known = self._captions[element.id] = (binding, binding_title(binding))
        return known[1]

    def open_for(self, element_id: str) -> None:
        """Select the object, which restores its processing, and show the settings at it."""
        self._dismissed_id = ""
        self._folded = False
        canvas = self.mw.canvas_controller
        if str(getattr(canvas.selection_subject, "id", "") or "") != str(element_id):
            canvas.select_element_on_canvas(element_id)
        self.settings.refresh()

    def _subject_may_change(self, *_args) -> None:
        self.settings.refresh()

    def _selected_id(self) -> str:
        return self.panel.current_selection_context_token().element_id

    def _subject(self) -> str:
        """The object whose settings the panel holds, when they may be shown at it."""
        if not self._shown:
            return ""
        element_id = self._selected_id()
        binding = self.mw.deferred_cv_binding
        if not element_id or element_id == self._dismissed_id or binding.other_mode(element_id):
            return ""
        return element_id if binding.has_binding(element_id) or element_id == self._edited_id else ""

    # -- content ---------------------------------------------------------

    def _refresh(self) -> None:
        element_id = self._subject()
        if self._selected_id() != self._dismissed_id:
            self._dismissed_id = ""
        steps = self.settings.steps() if element_id else ()
        if element_id != self._element_id:
            self._element_id = element_id
            self._agent_notes.clear()
            self._step_id = ""
            self._unfolded_over_image = False
        if not steps:
            self._element_id = ""
            if self.card is not None and isValid(self.card):
                self.card.hide()
            return
        ids = {step.id for step in steps}
        self._agent_notes = {key: note for key, note in self._agent_notes.items() if key[0] in ids}
        if self._step_id not in ids:
            self._step_id = next((step.id for step in steps if step.params and step.editable), steps[0].id)
        card = self._card()
        card.show_steps(self._title(steps), steps, self._step_id, self._agent_notes)
        self._on_pending(self.panel.automatic_compute.pending)
        self._place()
        # New controls know their final size once their style is applied.
        self._follow.start()

    def offers_run(self, element_id: str) -> bool:
        """The card at this object already has the button that starts its calculation."""
        return (self._element_id == element_id and self.card is not None
                and isValid(self.card) and self.card.isVisible())

    def _on_pending(self, pending) -> None:
        if self._element_id and self.card is not None and isValid(self.card):
            self.card.set_run_pending(pending is not None and pending.element_id == self._element_id)
            self._follow.start()

    def _title(self, steps) -> str:
        mode = self.settings.mode()
        if mode == UI_MODE_PIPELINE_LINEAR:
            return QCoreApplication.translate("CVSettingsCard", "Цепочка обработки")
        if mode == UI_MODE_PIPELINE_GRAPH:
            return QCoreApplication.translate("CVSettingsCard", "Граф обработки")
        return steps[0].title

    def _card(self) -> CVSettingsCard:
        pane = self.mw.canvas_workspace.active_pane()
        viewport = pane.scroll_area.viewport()
        if self.card is None or not isValid(self.card) or self.card.parentWidget() is not viewport:
            if self.card is not None and isValid(self.card):
                self.card.hide()
                self.card.deleteLater()
            self.card = card = CVSettingsCard(viewport)
            card.value_edited.connect(self._edit)
            card.step_selected.connect(self._select_step)
            card.run_requested.connect(lambda: self.panel.apply(force_save=True))
            card.panel_requested.connect(self.mw.capture_bridge.show_cv_panel)
            card.dismissed.connect(self._dismiss)
            card.fold_requested.connect(self._toggle_fold)
            self._watch(pane.canvas_view)
        return self.card

    def _edit(self, step_id, name, value, preview) -> None:
        try:
            self.settings.set_value(step_id, name, value, preview=preview)
        except (ValueError, RuntimeError) as exc:
            self.mw.update_status_bar(str(exc))
        # The owner may have refused or normalized the value.
        self.settings.refresh()

    def _select_step(self, step_id: str) -> None:
        self._step_id = step_id
        self._refresh()

    def _dismiss(self) -> None:
        self._dismissed_id = self._element_id
        self._refresh()

    def _toggle_fold(self) -> None:
        if self.card.folded:
            self._folded, self._unfolded_over_image = False, True
        elif self._unfolded_over_image:
            self._unfolded_over_image = False
        else:
            self._folded = True
        self._place()

    # -- edits made elsewhere --------------------------------------------

    def _on_edited(self, edit: ParameterEdit) -> None:
        element_id = self._selected_id()
        if element_id and element_id != self._edited_id:
            self._edited_id = element_id
            self._refresh()
        if not self._element_id:
            return
        step = next(step for step in self.settings.steps() if step.id == edit.step_id)
        param = next(param for param in step.params if param.name == edit.name)
        before, after = value_text(param, edit.before), value_text(param, edit.after)
        key = (edit.step_id, edit.name)
        if edit.author == AGENT:
            self._agent_notes[key] = QCoreApplication.translate(
                "CVSettingsCard", "Агент: {before} → {after}").format(before=before, after=after)
            self._step_id = edit.step_id
        else:
            self._agent_notes.pop(key, None)
        self._refresh()
        if edit.author == AGENT:
            self.card.reveal(edit.name)
        # New rows get their geometry on the next pass of the event loop.
        QTimer.singleShot(0, self, lambda: self._report(edit, before, after))

    def _report(self, edit, before: str, after: str) -> None:
        if self._element_id and isValid(self.card) and self.card.isVisible():
            self.field_edited.emit(CanvasFieldEdit(
                self.card.field_rect(edit.step_id, edit.name),
                self.card.parentWidget(), edit, before, after, self._element_id))

    def field_rect(self, change: CanvasFieldEdit) -> QRect | None:
        """Where the edited field is now, in the coordinates of ``change.viewport``."""
        if (change.element_id != self._element_id or self.card is None or not isValid(self.card)
                or not self.card.isVisible() or self.card.parentWidget() is not change.viewport):
            return None
        return self.card.field_rect(change.edit.step_id, change.edit.name)

    def show_field(self, change: CanvasFieldEdit) -> None:
        """Open the step of an earlier edit again; several edits may arrive at once."""
        if self.field_rect(change) is not None:
            self._select_step(change.edit.step_id)
            self.card.reveal(change.edit.name)

    # -- place -----------------------------------------------------------

    def _watch(self, view) -> None:
        if self._view is view:
            return
        if self._view is not None and isValid(self._view):
            self._view.removeEventFilter(self)
        self._view = view
        view.installEventFilter(self)
        # The map covers the image without repainting it.
        self.mw.canvas_map_layer.installEventFilter(self)

    def eventFilter(self, _watched, event) -> bool:
        # Zoom, scroll, a dragged frame and a new image all repaint the view.
        if self._element_id and event.type() in (
                QEvent.Type.Paint, QEvent.Type.Move, QEvent.Type.Resize):
            self._follow.start()
        elif event.type() == QEvent.Type.LanguageChange:
            self._captions.clear()
            self.settings.refresh()
        return False

    def _place(self) -> None:
        if not self._element_id or self.card is None or not isValid(self.card):
            return
        pane = self.mw.canvas_workspace.active_pane()
        area = pane.scroll_area.viewport().rect()
        region = element_region(self.mw, pane, self._element_id)
        if region is None or not region.intersects(area) or self.mw.canvas_map_layer.covers_image:
            self.card.hide()
            return
        minimap = getattr(self.mw, "_navigator_overlay", None)
        taken = minimap.geometry() if minimap is not None and minimap.isVisible() else QRect()
        if not self.card.place(region, area, self._folded, taken) and self._unfolded_over_image:
            self.card.place_over(area)
        else:
            self._unfolded_over_image = False


__all__ = ["CanvasCVSettings", "CanvasFieldEdit", "SHOWN_SETTING_KEY"]
