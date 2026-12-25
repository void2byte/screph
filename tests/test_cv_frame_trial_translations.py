"""Frame trial texts are found only under the contexts their calls use at run time."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTranslator
from PySide6.QtWidgets import QMenu

from screen_selector.cv.frame_trials.comparison import TrialCanvasComparison
from screen_selector.cv.frame_trials.menu import add_actions
from screen_selector.cv.frame_trials.pinning import PinnedFrameSession
from screen_selector.cv.pipeline.method_graph_ui.target_inspection_dialog import open_target_inspection


class _Trials(QObject):
    """A real QObject, so ``tr`` resolves to the class name as in the application."""

    def __init__(self):
        super().__init__()
        self.host = None
        self.is_running = True
        self.run_id = ""
        self.editable = False
        self.pinned = False
        self.viewing = False
        self.selected_result = None
        self.panel = SimpleNamespace(mw=SimpleNamespace())
        self.store = SimpleNamespace(list_saved=lambda: [
            {"metadata": {"mode": "CV", "indices": [1, 2]}, "run_id": "0123456789"}])

    def selected_indices(self):
        return [0, 1, 2]

    def can_start(self):
        return False


class _GraphHost(QObject):
    def __init__(self):
        super().__init__()
        self.graph_view = SimpleNamespace(get_selected_node=lambda: None)
        self._panel = None
        self.messages = []

    def set_status_message(self, text):
        self.messages.append(text)


def _cyrillic(text):
    return any("а" <= letter.lower() <= "я" for letter in text)


@pytest.mark.parametrize("locale", ["en_US", "zh_CN"])
def test_frame_trial_texts_are_translated_in_the_contexts_the_code_uses(qtbot, qapp, locale):
    translator = QTranslator()
    root = Path(__file__).resolve().parents[1] / "i18n"
    assert translator.load(str(root / f"{locale}_auto.qm"))
    trials, host, menu = _Trials(), _GraphHost(), QMenu()
    qtbot.addWidget(menu)
    qapp.installTranslator(translator)
    try:
        texts = [action.text() for action in add_actions(menu, trials)]
        texts += [action.text() for action in menu.actions()]
        assert "3" in texts[0]
        comparison = TrialCanvasComparison(trials)
        for call in (comparison._services, comparison.retain_current, PinnedFrameSession(trials).enter):
            with pytest.raises(ValueError) as error:
                call()
            texts.append(str(error.value))
        open_target_inspection(host)
        texts += host.messages
        assert len(host.messages) == 1
        assert all(texts) and not any(_cyrillic(text) for text in texts), texts
    finally:
        qapp.removeTranslator(translator)
