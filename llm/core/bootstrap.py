import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication


def main() -> int:
    if not logging.getLogger().hasHandlers():
        try:
            from logging_config import ensure_logging_configured

            ensure_logging_configured(log_level=logging.INFO)
        except Exception:
            logging.basicConfig(level=logging.INFO)
    this_dir = Path(__file__).resolve().parent
    parent_dir = this_dir.parent
    project_root = parent_dir.parent
    for p in (str(project_root), str(this_dir), str(parent_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)

    try:
        from gui.llm_settings_tab import LLMSettingsTab
    except Exception:
        from gui.llm_settings_tab import LLMSettingsTab

    app = QApplication(sys.argv)
    window = LLMSettingsTab()
    window.setWindowTitle("LLM Settings")
    window.resize(860, 900)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
