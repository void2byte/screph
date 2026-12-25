import xml.etree.ElementTree as ET
from pathlib import Path


def test_icons_qrc_contains_required_runtime_aliases():
    qrc = Path("assets/icons.qrc").read_text(encoding="utf-8")

    for alias in (
        "openai_page.svg",
        "anthropic_page.svg",
        "gemini_page.svg",
        "yandex_page.svg",
        "record.svg",
        "action_link.svg",
        "action_unlink.svg",
        "action_activate_view.svg",
        "action_cv_settings.svg",
        "action_grid.svg",
        "action_copy.svg",
        "action_refresh.svg",
        "action_flicker.svg",
        "action_draw_line.svg",
        "action_undo.svg",
        "action_redo.svg",
        "action_export.svg",
        "action_lock.svg",
        "action_unlock.svg",
        "action_up.svg",
        "action_down.svg",
        "action_generic.svg",
        "action_keyboard.svg",
        "action_key_click.svg",
        "action_text_input.svg",
        "action_mouse.svg",
        "action_mouse_click.svg",
        "action_pointer_move.svg",
        "action_scroll.svg",
        "action_first_frame.svg",
        "action_last_frame.svg",
        "action_session_start.svg",
        "action_session_stop.svg",
        "action_state.svg",
        "action_release.svg",
        "pause.svg",
        "prev_frame.svg",
        "play.svg",
        "next_frame.svg",
        "settings_llm.svg",
        "workspace_fit.svg",
        "workspace_layout.svg",
        "workspace_reset.svg",
        "workspace_minimap.svg",
        "nav_account.svg",
        "nav_support.svg",
        "nav_settings.svg",
        "nav_tray.svg",
        "nav_llm.svg",
        "nav_ai_agent.svg",
        "nav_cv.svg",
        "nav_yolo.svg",
        "nav_selector.svg",
        "nav_input.svg",
        "nav_ide.svg",
        "nav_voice.svg",
        "nav_logging.svg",
        "nav_docs.svg",
    ):
        assert f'<file alias="{alias}">' in qrc


def test_icons_qrc_referenced_files_exist():
    qrc_path = Path("assets/icons.qrc")
    root = ET.fromstring(qrc_path.read_text(encoding="utf-8"))

    missing = []
    for file_node in root.findall(".//file"):
        relative_path = (file_node.text or "").strip()
        if not relative_path:
            missing.append(file_node.attrib.get("alias", "<empty>"))
            continue
        if not (qrc_path.parent / relative_path).exists():
            missing.append(file_node.attrib.get("alias", relative_path))

    assert missing == []
