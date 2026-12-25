"""Centralized color palette and style factories for the account and chat modules."""


# ── Color palette ──────────────────────────────────────────────────

COLORS = {
    # Accent
    "primary": "#0d6efd",
    "primary_hover": "#0b5ed7",
    "primary_pressed": "#0a58ca",
    # Statuses
    "success": "#4CAF50",
    "success_dark": "#388E3C",
    "danger": "#f44336",
    "danger_hover": "#d32f2f",
    "danger_pressed": "#b71c1c",
    "warning": "#ff9800",
    "muted": "#6c757d",
    # Message bubbles
    "user_bubble_bg": "rgba(13, 110, 253, 0.15)",
    "user_bubble_border": "rgba(13, 110, 253, 0.3)",
    "dev_bubble_bg": "rgba(25, 135, 84, 0.15)",
    "dev_bubble_border": "rgba(25, 135, 84, 0.3)",
    # Background
    "disabled_bg": "#6c757d",
    "disabled_fg": "#ced4da",
}


# ── Button style factories ─────────────────────────────────────────

def _button_style(bg: str, hover: str, pressed: str) -> str:
    return f"""
        QPushButton {{
            background-color: {bg};
            color: white;
            border: none;
            border-radius: 6px;
            padding: 8px 16px;
            font-weight: bold;
        }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:pressed {{ background-color: {pressed}; }}
        QPushButton:disabled {{ background-color: {COLORS['disabled_bg']}; color: {COLORS['disabled_fg']}; }}
    """


def primary_button_style() -> str:
    return _button_style(COLORS["primary"], COLORS["primary_hover"], COLORS["primary_pressed"])


def danger_button_style() -> str:
    return _button_style(COLORS["danger"], COLORS["danger_hover"], COLORS["danger_pressed"])


# ── GroupBox styles ────────────────────────────────────────────────────

def group_box_style() -> str:
    return """
        QGroupBox {
            font-weight: bold;
            border: 1px solid rgba(255, 255, 255, 0.1);
            border-radius: 10px;
            margin-top: 20px;
            padding-top: 15px;
            background-color: rgba(255, 255, 255, 0.03);
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 15px;
            padding: 0 5px;
            background-color: transparent;
            color: palette(window-text);
            font-weight: bold;
            font-size: 13px;
        }
    """


# ── Chat element styles ──────────────────────────────────────────────

# A half-transparent neutral line is visible on both light and dark surfaces.
LINE = "rgba(128, 128, 128, 0.35)"


def composer_style() -> str:
    """One frame around the text, its attachment and its actions."""
    return f"""
        QFrame#supportChatComposer {{
            border: 1px solid {LINE};
            border-radius: 10px;
            background-color: palette(base);
        }}
        QFrame#supportChatComposer[active="true"] {{ border-color: {COLORS['primary']}; }}
        QTextEdit#supportChatMessageEdit {{ border: none; background: transparent; }}
    """


def scroll_area_style() -> str:
    return """
        QScrollArea {
            border: none;
            background: transparent;
        }
    """


def bubble_style(is_developer: bool) -> str:
    if is_developer:
        bg = COLORS["dev_bubble_bg"]
        border = COLORS["dev_bubble_border"]
    else:
        bg = COLORS["user_bubble_bg"]
        border = COLORS["user_bubble_border"]
    return f"""
        QFrame#supportChatMessageBubble {{
            border-radius: 12px;
            border: 1px solid {border};
            background-color: {bg};
        }}
    """


def new_messages_button_style() -> str:
    return f"""
        QPushButton {{
            background-color: {COLORS['primary']};
            color: white;
            border: none;
            border-radius: 11px;
            padding: 4px 12px;
            margin-bottom: 6px;
        }}
        QPushButton:hover {{ background-color: {COLORS['primary_hover']}; }}
    """


def notice_style() -> str:
    return f"""
        QFrame#supportChatNotice {{
            border: 1px solid {COLORS['warning']};
            border-radius: 8px;
            background-color: rgba(255, 152, 0, 0.12);
        }}
        QPushButton#supportChatConfirmDraft {{
            padding: 4px 10px;
        }}
    """


def request_card_style() -> str:
    """A quiet card; one that waits for the person has an accent border."""
    return f"""
        QFrame#supportRequestCard {{
            border: 1px solid {LINE};
            border-radius: 10px;
            background-color: palette(alternate-base);
        }}
        QFrame#supportRequestCard[attention="true"] {{ border-color: {COLORS['primary']}; }}
    """


def quiet_panel_style(name: str) -> str:
    return f"QFrame#{name} {{ border: 1px solid {LINE}; border-radius: 10px; }}"


def card_button_style(*, primary: bool = False) -> str:
    if not primary:
        return "QPushButton { padding: 4px 10px; }"
    return primary_button_style().replace("padding: 8px 16px;", "padding: 5px 12px;")


def request_strip_style() -> str:
    return f"""
        QPushButton, QToolButton {{
            border: 1px solid {LINE};
            border-radius: 8px;
            padding: 4px 8px;
            text-align: left;
        }}
        QPushButton:hover, QToolButton:hover, QPushButton:focus, QToolButton:focus {{
            border-color: {COLORS['primary']};
        }}
        QToolButton#supportRequestMore {{ padding-right: 18px; }}
    """


def attachment_chip_style() -> str:
    return f"""
        QFrame#supportChatAttachment {{
            border: 1px solid {LINE};
            border-radius: 8px;
            background-color: palette(alternate-base);
        }}
    """


# ── Account styles ────────────────────────────────────────────────────

def account_icon_style(logged_in: bool) -> str:
    bg = COLORS["success"] if logged_in else "palette(dark)"
    fg = "white" if logged_in else "palette(window-text)"
    return f"""
        QLabel {{
            background-color: {bg};
            border-radius: 16px;
            color: {fg};
            font-weight: bold;
            font-size: 14px;
        }}
    """


def status_indicator_style(online: bool) -> str:
    color = COLORS["success"] if online else COLORS["danger"]
    return f"""
        QLabel {{
            background-color: {color};
            border-radius: 6px;
        }}
    """


def status_color(status: str) -> str:
    """Returns the CSS color for a status text label."""
    return {
        "success": COLORS["success"],
        "active": COLORS["success"],
        "online": COLORS["success"],
        "error": COLORS["danger"],
        "expired": COLORS["danger"],
        "warning": COLORS["warning"],
        "checking": COLORS["warning"],
    }.get(status, COLORS["muted"])
