#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smoke script for dynamic UI translation components.

By default this runs headlessly and exits. Use ``--interactive`` to open the
manual preview window with language buttons.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

if "--interactive" not in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.ui.ui_components_manager import (  # noqa: E402
    UIComponentsManager,
)
from settings_modules.settings_manager import SettingsManager  # noqa: E402
from i18n.translation_manager import TranslationManager  # noqa: E402


class TranslationPreviewWindow(QMainWindow):
    """Small preview window for checking dynamic UI translations."""

    def __init__(self, *, initial_language: str | None = "ru_RU", settings_manager=None):
        super().__init__()
        self.setWindowTitle("Test UI Translation")
        self.setGeometry(100, 100, 1200, 600)

        self.settings_manager = settings_manager or SettingsManager.instance()
        self.translation_manager = TranslationManager(self.settings_manager)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        self.create_language_buttons(main_layout)

        self.ui_manager = UIComponentsManager(self, self.translation_manager)

        ui_layout = QHBoxLayout()
        main_layout.addLayout(ui_layout)
        self.ui_manager.setup_ui(ui_layout)

        if initial_language:
            self.translation_manager.change_language(initial_language)

    def create_language_buttons(self, layout: QVBoxLayout) -> None:
        """Creates manual language-switch buttons."""
        buttons_layout = QHBoxLayout()

        ru_button = QPushButton(self.tr("Русский"))
        ru_button.clicked.connect(
            lambda: self.translation_manager.change_language("ru_RU")
        )
        buttons_layout.addWidget(ru_button)

        en_button = QPushButton("English")
        en_button.clicked.connect(
            lambda: self.translation_manager.change_language("en_US")
        )
        buttons_layout.addWidget(en_button)

        zh_button = QPushButton("简体中文")
        zh_button.clicked.connect(
            lambda: self.translation_manager.change_language("zh_CN")
        )
        buttons_layout.addWidget(zh_button)

        buttons_layout.addStretch()
        layout.addLayout(buttons_layout)


def _build_app() -> QApplication:
    return QApplication.instance() or QApplication([sys.argv[0]])


def run_smoke() -> int:
    """Run the preview with isolated settings, without editing user preferences."""
    with TemporaryDirectory(prefix="screph-translation-") as directory:
        settings = SettingsManager(settings_file=str(Path(directory) / "settings.json"))
        return _run_smoke(settings)


def _run_smoke(settings_manager) -> int:
    app = _build_app()
    window = TranslationPreviewWindow(initial_language="ru_RU", settings_manager=settings_manager)
    try:
        app.processEvents()
        assert window.translation_manager.get_current_language() == "ru_RU"
        strategy = window.ui_manager.recording_strategy_combo
        assert strategy is not None
        action_index = strategy.findData("action_sequence")
        assert action_index >= 0
        strategy.setCurrentIndex(action_index)
        assert window.translation_manager.change_language("en_US") is True
        app.processEvents()
        assert window.translation_manager.get_current_language() == "en_US"
        assert strategy.currentData() == "action_sequence"
        assert window.translation_manager.change_language("zh_CN") is True
        app.processEvents()
        assert window.translation_manager.get_current_language() == "zh_CN"
        assert QCoreApplication.translate("TranslationManager", "Language") == "语言"
        assert window.ui_manager.settings_group is not None
        assert strategy.currentData() == "action_sequence"
        print("UI translation smoke: ok")
        return 0
    finally:
        window.translation_manager.cleanup()
        window.close()
        window.deleteLater()
        app.processEvents()


def run_interactive() -> int:
    """Opens the manual translation preview window."""
    app = _build_app()
    app.setApplicationName("UI Translation Test")
    window = TranslationPreviewWindow()
    window.show()
    return app.exec()


def test_ui_translation_smoke() -> None:
    assert run_smoke() == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Open the manual UI preview instead of running a headless smoke.",
    )
    args = parser.parse_args(argv)

    if args.interactive:
        return run_interactive()
    return run_smoke()


if __name__ == "__main__":
    raise SystemExit(main())
