"""The composite frame keeps one name in Canvas, timeline, agent cards and both catalogs."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SAMPLES = (
    ("FramePiecesCanvasController", "Сборный кадр", "Composite frame", "拼合帧"),
    ("FramePiecesCanvasController", "Вырезка {id} ({width}×{height})", "Piece {id} ({width}×{height})", "拼块 {id}（{width}×{height}）"),
    ("FramePiecesCanvasController", "Переупаковать вырезки", "Repack pieces", "重新排列拼块"),
    ("CVAdvancedTimelineWidget", "Переупаковать сборный кадр", "Repack the composite frame", "重新排列拼合帧"),
    ("CVAdvancedTimelineWidget", "Обрезать пустые поля сборного кадра", "Trim empty margins of the composite frame", "裁去拼合帧的空白边距"),
    ("CVAdvancedTimelineWidget", "Добавить в сборный кадр изображение из файла", "Add an image from a file to the composite frame", "从文件向拼合帧添加图像"),
    ("SnipPlacementService", "Сборный кадр {number} переупакован: {width}×{height}.", "Composite frame {number} repacked: {width}×{height}.", "拼合帧 {number} 已重新排列：{width}×{height}。"),
    ("SnipPlacementService", "В сборном кадре нет вырезки {subject}.", "The composite frame has no piece {subject}.", "拼合帧中没有拼块 {subject}。"),
    ("AgentScreenSnip", "Изменить раскладку сборного кадра", "Change the composite frame layout", "更改拼合帧布局"),
    ("AgentActionCard", "Добавить изображение в сборный кадр", "Add an image to the composite frame", "向拼合帧添加图像"),
)


def test_contexts_are_the_class_names_the_code_translates_under(qapp):
    from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
    from screen_selector.selector.application.snip_placement import SnipPlacementService
    from screen_selector.selector.ui.canvas.frame_pieces import FramePiecesCanvasController

    classes = (FramePiecesCanvasController, CVAdvancedTimelineWidget, SnipPlacementService)
    assert [item.staticMetaObject.className() for item in classes] == [
        "FramePiecesCanvasController", "CVAdvancedTimelineWidget", "SnipPlacementService"]


def test_composite_frame_labels_are_translated(qapp):
    from PySide6.QtCore import QTranslator

    for locale, column in (("en_US", 2), ("zh_CN", 3)):
        translator = QTranslator()
        assert translator.load(str(ROOT / "i18n" / f"{locale}_auto.qm"))
        for sample in SAMPLES:
            context, source = sample[0], sample[1]
            assert translator.translate(context, source) == sample[column], (locale, context, source)


def test_old_names_of_the_composite_frame_are_gone_from_the_code():
    files = (
        "screen_selector/selector/ui/canvas/frame_pieces.py",
        "screen_selector/cv/timeline/widget.py",
        "screen_selector/selector/application/snip_placement.py",
        "ai_agent/adapters/screen_snip.py",
        "ai_agent/ui/action_card.py",
    )
    text = "".join((ROOT / path).read_text(encoding="utf-8") for path in files)
    for old in ("Раскладка кадра\"", "раскладку кадра", "раскладки кадра", "В раскладке кадра",
                "Переупаковать вырезки кадра", "Обрезать пустые поля кадра", "Дополнить кадр изображением"):
        assert old not in text, old
    for source in {sample[1] for sample in SAMPLES}:
        assert source in text, source
