"""
Script history: the last 10 scripts.
"""

import json
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Signal, QEvent
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QComboBox,
    QLabel,
)

from utils.app_paths import get_runtime_file


class ScriptHistoryWidget(QWidget):
    """Widget with the history of recent scripts."""
    
    script_selected = Signal(str)  # path
    
    MAX_HISTORY = 10
    
    def __init__(self, config_path: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self._config_path = config_path or self._default_config_path()
        self._history: List[str] = []
        self._setup_ui()
        self._load_history()
    
    def _default_config_path(self) -> Path:
        """Default path of the history file."""
        return get_runtime_file(
            "automation_runtime",
            "manager_gui",
            "automation_manager",
            "script_history.json",
        )
    
    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.label = QLabel()
        layout.addWidget(self.label)
        
        self.combo = QComboBox()
        self.combo.setMinimumWidth(200)
        self.combo.setPlaceholderText("")
        self.combo.currentTextChanged.connect(self._on_selection_changed)
        layout.addWidget(self.combo, 1)
        self.retranslate_ui()
    
    def _load_history(self):
        """Loads the history from a file."""
        try:
            if self._config_path.exists():
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                self._history = data.get("history", [])[:self.MAX_HISTORY]
                self._update_combo()
        except Exception:
            self._history = []
    
    def _save_history(self):
        """Saves the history to a file."""
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            data = {"history": self._history}
            self._config_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass
    
    def _update_combo(self):
        """Updates the combobox from the history."""
        self.combo.blockSignals(True)
        self.combo.clear()
        for path in self._history:
            # Show the full path
            self.combo.addItem(path, path)
        self.combo.setPlaceholderText(self.tr("Выберите скрипт..."))
        self.combo.blockSignals(False)
    
    def _on_selection_changed(self, text: str):
        if not text:
            return
        # Get the full path from userData
        idx = self.combo.currentIndex()
        if idx >= 0:
            path = self.combo.itemData(idx)
            if path:
                self.script_selected.emit(path)
    
    # Public methods
    def add_script(self, path: str):
        """Adds a script to the history."""
        if not path:
            return
        
        # Remove it if it already exists
        if path in self._history:
            self._history.remove(path)
        
        # Add to the beginning
        self._history.insert(0, path)
        
        # Truncate to MAX_HISTORY
        self._history = self._history[:self.MAX_HISTORY]
        
        self._update_combo()
        self._save_history()
    
    def get_history(self) -> List[str]:
        """Returns the list of recent scripts."""
        return self._history.copy()
    
    def clear_history(self):
        """Clears the history."""
        self._history = []
        self._update_combo()
        self._save_history()

    def retranslate_ui(self) -> None:
        self.label.setText(self.tr("Недавние:"))
        self.combo.setPlaceholderText(self.tr("Выберите скрипт..."))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
