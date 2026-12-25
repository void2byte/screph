from PySide6.QtWidgets import QHBoxLayout, QWidget

from ide_interaction.codegen.gui.chat_attachment_controller import (
    ChatAttachmentController,
)


def _controller(qapp):
    parent = QWidget()
    bar = QWidget(parent)
    layout = QHBoxLayout(bar)
    statuses = []
    controller = ChatAttachmentController(
        parent=parent,
        bar=bar,
        layout=layout,
        translate=lambda text: text,
        set_status=lambda text, **kwargs: statuses.append((text, kwargs)),
    )
    controller.initialize()
    return parent, bar, controller, statuses


def test_chat_attachment_controller_deduplicates_and_detects_stale_files(
    qapp,
    tmp_path,
):
    attachment = tmp_path / "context.py"
    attachment.write_text("x = 1\n", encoding="utf-8", newline="\n")
    parent, bar, controller, statuses = _controller(qapp)

    added = controller.add_paths([attachment, str(attachment)])

    assert added == (attachment,)
    assert controller.pending_count == 1
    assert controller.pending_paths == (attachment,)
    assert bar.isHidden() is False
    assert statuses[0][0].endswith("context.py")

    attachment.write_text("x = 100\n", encoding="utf-8", newline="\n")
    consumed = controller.consume()

    assert consumed == [attachment]
    assert controller.pending_count == 0
    assert controller.last_consumed_stale_paths == (attachment,)

    parent.deleteLater()
    qapp.processEvents()


def test_chat_attachment_controller_remove_clears_pending_path(qapp, tmp_path):
    attachment = tmp_path / "notes.md"
    attachment.write_text("notes", encoding="utf-8")
    parent, _, controller, _ = _controller(qapp)
    controller.add_paths([attachment])

    controller.remove(attachment)

    assert controller.pending_paths == ()
    assert controller.pending_count == 0

    parent.deleteLater()
    qapp.processEvents()
