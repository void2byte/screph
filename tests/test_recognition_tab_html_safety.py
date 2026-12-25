from voice_control.ui.recognition_tab import (
    _html_error,
    _html_label_value,
    _html_pre,
    _html_text,
)


def test_recognition_result_html_helpers_escape_dynamic_text() -> None:
    assert _html_text("voice <tag>&value") == "voice &lt;tag&gt;&amp;value"
    assert _html_pre("line <b>bold</b>\nnext") == (
        "<pre>line &lt;b&gt;bold&lt;/b&gt;\nnext</pre>"
    )

    label_value = _html_label_value("Файл", "bad <name>&.wav")
    assert "<name>" not in label_value
    assert "bad &lt;name&gt;&amp;.wav" in label_value

    error = _html_error("Ошибка", "<script>alert(1)</script>")
    assert "<script>" not in error
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in error
