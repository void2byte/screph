from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

from .data import DocPage, filter_html_for_language


def _mix_color(left: QColor, right: QColor, amount: float) -> QColor:
    clamped = max(0.0, min(1.0, float(amount)))
    return QColor(
        round(left.red() * (1.0 - clamped) + right.red() * clamped),
        round(left.green() * (1.0 - clamped) + right.green() * clamped),
        round(left.blue() * (1.0 - clamped) + right.blue() * clamped),
        round(left.alpha() * (1.0 - clamped) + right.alpha() * clamped),
    )


def _palette_css_tokens(palette: QPalette | None) -> dict[str, str]:
    if palette is None:
        palette = QPalette()

    base = QColor(palette.color(QPalette.ColorRole.Base))
    text = QColor(palette.color(QPalette.ColorRole.Text))
    link = QColor(palette.color(QPalette.ColorRole.Link))
    alt_base = QColor(palette.color(QPalette.ColorRole.AlternateBase))
    is_dark = base.lightnessF() < 0.5

    border = _mix_color(base, text, 0.18 if is_dark else 0.12)
    code_bg = _mix_color(
        base, alt_base if alt_base.isValid() else text, 0.55 if is_dark else 0.65
    )
    code_text = _mix_color(text, link, 0.08 if is_dark else 0.03)
    heading1 = _mix_color(text, link, 0.22 if is_dark else 0.16)
    heading2 = _mix_color(text, link, 0.17 if is_dark else 0.11)
    heading3 = _mix_color(text, link, 0.12 if is_dark else 0.07)
    muted = _mix_color(text, base, 0.38 if is_dark else 0.46)

    return {
        "body_bg": base.name(),
        "body_text": text.name(),
        "link": link.name(),
        "heading1": heading1.name(),
        "heading2": heading2.name(),
        "heading3": heading3.name(),
        "border": border.name(),
        "code_bg": code_bg.name(),
        "code_text": code_text.name(),
        "muted": muted.name(),
        "strong": text.name(),
    }


def build_page_document(
    page: DocPage,
    language_code: str,
    palette: QPalette | None = None,
) -> str:
    body = filter_html_for_language(page.html, language_code)
    colors = _palette_css_tokens(palette)
    return f"""
    <html>
      <head>
        <meta charset="utf-8" />
        <style>
          body {{
            font-family: "Segoe UI", "Noto Sans", sans-serif;
            color: {colors["body_text"]};
            background: {colors["body_bg"]};
            margin: 0;
            padding: 22px 26px 34px;
            line-height: 1.58;
          }}
          h1 {{
            margin: 0 0 18px;
            font-size: 28px;
            font-weight: 700;
            color: {colors["heading1"]};
          }}
          h2 {{
            margin: 28px 0 12px;
            font-size: 22px;
            font-weight: 700;
            color: {colors["heading2"]};
          }}
          h3 {{
            margin: 22px 0 10px;
            font-size: 17px;
            font-weight: 700;
            color: {colors["heading3"]};
          }}
          p {{
            margin: 0 0 12px;
          }}
          ul, ol {{
            margin: 0 0 14px 24px;
            padding: 0;
          }}
          li {{
            margin: 0 0 8px;
          }}
          table {{
            border-collapse: collapse;
          }}
          th, td {{
            padding: 6px 10px;
            vertical-align: top;
          }}
          a {{
            color: {colors["link"]};
            text-decoration: none;
          }}
          a:hover {{
            text-decoration: underline;
          }}
          a:visited {{
            color: {colors["link"]};
          }}
          code {{
            font-family: "Cascadia Mono", "Consolas", monospace;
            color: {colors["code_text"]};
            background: {colors["code_bg"]};
            border-radius: 4px;
            padding: 1px 4px;
          }}
          strong {{
            color: {colors["strong"]};
          }}
          em {{
            color: {colors["muted"]};
          }}
          .doc-section {{
            margin-top: 8px;
            padding-top: 4px;
            border-top: 1px solid {colors["border"]};
          }}
          .doc-section:first-of-type {{
            border-top: none;
            padding-top: 0;
          }}
          .toc-list > li {{
            margin-bottom: 16px;
          }}
        </style>
      </head>
      <body>
        {body}
      </body>
    </html>
    """
