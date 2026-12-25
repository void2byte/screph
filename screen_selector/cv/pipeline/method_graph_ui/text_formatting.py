from __future__ import annotations

from html import escape


def plain_tooltip_html(text: object) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"
