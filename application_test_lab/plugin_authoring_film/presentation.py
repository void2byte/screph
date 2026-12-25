"""Speech boundaries over actual owner actions; functional mode has no holds."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox


def begin_creation(ex, manager):
    yield from ex.film_cue("03a", window=manager, target=manager.create_button)
    yield from ex.film_barrier()


def creation_fields(ex, dialog, *, identity, title, objective):
    presenter = getattr(ex, "presentation", None)
    yield from ex.film_cue("03b", window=dialog, target=dialog.title_edit)
    if presenter is None:
        dialog.identity.setText(identity)
        dialog.title_edit.setText(title)
    else:
        yield from presenter.fill(dialog.identity, identity)
        yield from presenter.fill(dialog.title_edit, title)
    yield from ex.film_barrier()
    yield from ex.film_cue("03c", window=dialog, target=dialog.host)
    if presenter is None:
        dialog.host.setCurrentIndex(dialog.host.findData("mode"))
    else:
        yield from presenter.choose(dialog.host, "mode")
    yield from ex.film_barrier()
    yield from ex.film_cue("03d", window=dialog, target=dialog.objective)
    if presenter is None:
        dialog.objective.setPlainText(objective)
    else:
        # DemoPresentation.fill is intentionally a single-line/numeric action.
        # Commit this whole multiline value through the real Qt input method.
        yield from presenter.click(dialog.objective, feedback=False)
        yield from presenter.key(dialog.objective, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
        event = QInputMethodEvent()
        event.setCommitString(objective)
        QApplication.sendEvent(dialog.objective, event)
        if dialog.objective.toPlainText() != objective:
            raise AssertionError("Create dialog did not accept the exact multiline task")
        yield from presenter.click(dialog.title_edit, feedback=False)
    yield from ex.film_barrier()
    button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
    yield from ex.film_cue("03e", window=dialog, target=button)
    yield from ex.film_barrier()


def authoring_documents(ex, window, root, review):
    # All file changes happen before their corresponding utterance starts.
    yield from review(ex, window, root / "UI_TASK.md")
    yield from review(ex, window, root / "CDK_GUIDE.md")
    yield from ex.film_cue("04a", window=window)
    yield from ex.film_barrier()
    yield from review(ex, window, root / "UI_TASK.md")
    yield from ex.film_cue("04b", window=window, target=window.codegen_widget.chat_input)
    yield from ex.film_barrier()
    yield from ex.film_cue("04c", window=window, target=window.codegen_widget.chat_input)


def panel_source(root):
    """Find authored panel code passively; never import the plugin to review it."""
    root = Path(root).resolve(strict=True)
    candidates = []
    for path in sorted((root / "plugin_src").rglob("*.py")):
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("Authored review source escapes the personal plugin")
        text = path.read_text(encoding="utf-8")
        score = sum(marker in text for marker in ("filmValueMin", "preview_pipeline", "apply_pipeline", "cv.authoring"))
        candidates.append((score, path))
    if not candidates or max(score for score, _path in candidates) == 0:
        raise AssertionError("Actual authored panel source is not available for review")
    return max(candidates, key=lambda value: value[0])[1]


def review_authorship(ex, window, root, review):
    for beat, path in (("05a", root / "screph-plugin.json"),
                       ("05b", panel_source(root)),
                       ("05c", root / "AUTHORING_REPORT.md")):
        yield from review(ex, window, path)
        yield from ex.film_cue(beat, window=window)
        yield from ex.film_barrier()
