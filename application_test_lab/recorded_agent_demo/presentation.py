"""Cooperative offline scene using the existing demo host and speech owners."""
from PySide6.QtCore import QCoreApplication
from shiboken6 import isValid

from .contracts import load_recording
from .viewer import RecordedAgentDialog

RECORDED_DISCLOSURE = "Ответ получен заранее. При воспроизведении запрос к модели не отправляется."


def show_recorded_agent(ex, recording_id, *, root=None, narrate=False, show_origin=True):
    """Show exact recorded bytes. Surrounding scene owns narration by default.

    Set narrate only when the disclosure has been included in the shipped
    narration catalogue. No synthesis or network request occurs here.
    """
    reply = load_recording(recording_id, root=root)
    return (yield from show_verified_reply(ex, reply, narrate=narrate, show_origin=show_origin))


def show_verified_reply(ex, reply, *, narrate=False, show_origin=True, display=None):
    """Present an already integrity-verified inert reply; no runtime authority."""
    previous_host = getattr(ex, "host", None) or ex.selector
    presentation = getattr(ex, "presentation", None)
    dialog = RecordedAgentDialog(reply, ex.selector, show_origin=show_origin, display=display)
    def close():
        if narrate:
            voice = getattr(ex, "demo_narration", None)
            if voice is not None:
                voice.stop()
        if presentation is not None and isValid(previous_host):
            presentation.set_host(previous_host)
        ex.host = previous_host
        if isValid(dialog):
            dialog.close()
    ex.defer(close)
    try:
        dialog.showMaximized()
        dialog.raise_()
        ex.host = dialog
        if presentation is not None:
            presentation.set_host(dialog)
        yield ex.wait(lambda: dialog.isVisible() and dialog.transcript.isVisible(),
                      "Сохранённый запрос и ответ открыты", 10)
        if narrate:
            from ..narration import start_speaking
            start_speaking(ex, QCoreApplication.translate("RecordedAgentDialog", RECORDED_DISCLOSURE))
        bar = dialog.transcript.verticalScrollBar()
        bar.setValue(bar.minimum())
        timing = getattr(presentation, "timing", None)
        yield ex.settle(getattr(timing, "feedback", .5))
        # A finite number of pages keeps playback cancellable for long replies.
        pages = 0
        while pages < 6 and bar.value() < bar.maximum():
            if ex.cancel_requested:
                return {**reply.evidence(), "status": "cancelled"}
            bar.setValue(min(bar.maximum(), bar.value() + max(1, bar.pageStep())))
            pages += 1
            yield ex.settle(getattr(timing, "scroll", .3))
        # Keep the recorded dialog visible while the surrounding scene's
        # disclosure is spoken as well as when this helper owns narration.
        if narrate or getattr(ex, "demo_narration", None) is not None:
            from ..narration import finish_speaking
            yield from finish_speaking(ex)
        evidence = {**reply.evidence(), "label": dialog.recorded_label.text(), "scroll_pages": pages,
                    "status": "shown"}
        if display is not None:
            evidence["display"] = display.evidence()
        screenshot = getattr(ex, "screenshot", None)
        if callable(screenshot):
            evidence["screenshot"] = screenshot("recorded-agent-" + reply.recording_id)
        ex.final_evidence.setdefault("recorded_agent_replies", []).append(evidence)
        return evidence
    finally:
        close()
