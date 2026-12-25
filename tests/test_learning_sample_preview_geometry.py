"""Dataset preview metadata must not push the image window off screen."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

from learning_workspace.sample_preview_dialog import DatasetSamplePreviewDialog


def test_long_sample_name_keeps_preview_within_requested_width(qtbot, tmp_path):
    path = tmp_path / "image.png"
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    assert image.save(str(path))
    original_name = "production_capture_" + "a" * 200 + ".png"
    sample = SimpleNamespace(
        sample_id="sample:preview", artifact_ref="image", original_name=original_name,
        width=64, height=64,
    )
    store = SimpleNamespace(get_sample=lambda _: sample)
    artifacts = SimpleNamespace(resolve_ref=lambda _: path)
    dialog = DatasetSamplePreviewDialog(store, artifacts, sample.sample_id)
    qtbot.addWidget(dialog)
    dialog.resize(640, 520)
    dialog.show()
    qtbot.waitExposed(dialog)
    summary = dialog.findChild(QLineEdit, "learningDatasetSamplePreviewSummary")
    print(f"preview width={dialog.width()}, minimum={dialog.minimumSizeHint().width()}, "
          f"summary minimum={summary.minimumSizeHint().width()}")
    assert dialog.width() <= 640
    assert original_name in summary.text()
    assert summary.isReadOnly()
    assert summary.toolTip() == summary.text()
    summary.setFocus()
    qtbot.keyClick(summary, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert original_name in summary.selectedText()
    qtbot.keyClick(summary, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == summary.text()
    original_summary = summary.text()
    qtbot.keyClicks(summary, "attempted edit")
    assert summary.text() == original_summary
    assert dialog.image_view.height() > summary.height()
    for button in dialog.findChildren(QPushButton):
        assert button.isVisible()
        assert dialog.rect().contains(button.geometry())
