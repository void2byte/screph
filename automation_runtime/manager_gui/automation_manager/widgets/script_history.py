"""
История скриптов: Последние 10 скриптов.
"""

import json
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QComboBox,
    QLabel,
)

from utils.app_paths import get_runtime_file


class ScriptHistoryWidget(QWidget):
    """Виджет истории недавних скриптов."""
    
    script_selected = Signal(str)  # path
    
    MAX_HISTORY = 10
    
    def __init__(self, config_path: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self._config_path = config_path or self._default_config_path()
        self._history: List[str] = []
        self._setup_ui()
        self._load_history()
    
    def _default_config_path(self) -> Path:
        """Путь к файлу истории по умолчанию."""
        return get_runtime_file(
            "automation_runtime",
            "manager_gui",
            "automation_manager",
            "script_history.json",
        )
    
    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        label = QLabel("Недавние:")
        layout.addWidget(label)
        
        self.combo = QComboBox()
        self.combo.setMinimumWidth(200)
        self.combo.setPlaceholderText("Выберите скрипт...")
        self.combo.currentTextChanged.connect(self._on_selection_changed)
        layout.addWidget(self.combo, 1)
    
    def _load_history(self):
        """Загружает историю из файла."""
        try:
            if self._config_path.exists():
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                self._history = data.get("history", [])[:self.MAX_HISTORY]
                self._update_combo()
        except Exception:
            self._history = []
    
    def _save_history(self):
        """Сохраняет историю в файл."""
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
        """Обновляет комбобокс из истории."""
        self.combo.blockSignals(True)
        self.combo.clear()
        for path in self._history:
            # Показываем полный путь
            self.combo.addItem(path, path)
        self.combo.blockSignals(False)
    
    def _on_selection_changed(self, text: str):
        if not text:
            return
        # Получаем полный путь из userData
        idx = self.combo.currentIndex()
        if idx >= 0:
            path = self.combo.itemData(idx)
            if path:
                self.script_selected.emit(path)
    
    # Публичные методы
    def add_script(self, path: str):
        """Добавляет скрипт в историю."""
        if not path:
            return
        
        # Убираем если уже есть
        if path in self._history:
            self._history.remove(path)
        
        # Добавляем в начало
        self._history.insert(0, path)
        
        # Обрезаем до MAX_HISTORY
        self._history = self._history[:self.MAX_HISTORY]
        
        self._update_combo()
        self._save_history()
    
    def get_history(self) -> List[str]:
        """Возвращает список недавних скриптов."""
        return self._history.copy()
    
    def clear_history(self):
        """Очищает историю."""
        self._history = []
        self._update_combo()
        self._save_history()
