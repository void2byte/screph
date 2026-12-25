from gui.yolo_models_tab import _html_lines, _html_text, _plain_tooltip_html


def test_yolo_html_text_escapes_model_metadata() -> None:
    assert _html_text("nano < fast & safe") == "nano &lt; fast &amp; safe"


def test_yolo_html_lines_preserves_line_breaks_safely() -> None:
    assert _html_lines("first\n<script>") == "first<br>&lt;script&gt;"


def test_yolo_plain_tooltip_wraps_escaped_text() -> None:
    tooltip = _plain_tooltip_html("desc <fast&safe>\nnext")

    assert tooltip.startswith("<qt>")
    assert "desc &lt;fast&amp;safe&gt;<br>next" in tooltip
    assert "<fast&safe>" not in tooltip
