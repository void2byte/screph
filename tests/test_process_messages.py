"""Message texts outside widgets: translation with Qt, source text without it."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QTranslator

from screph_process.messages import QT_TRANSLATE_NOOP, translate

ROOT = Path(__file__).resolve().parents[1]
# One owner context each: a wrong context leaves the message in Russian.
SAMPLES = (
    ("LearningMessages", "Учебный датасет не удалось открыть"),
    ("LearningMessages", "Demo остановлен"),
    ("CodeIntegrationMessages", "Отменено пользователем"),
    ("HistoryEntry", "Создать элемент"),
    ("HistoryEntry", "Изменить геометрию элемента"),
    ("RosIntegrationDialog", "ROS отключается"),
)


@pytest.fixture(params=["en_US", "zh_CN"])
def installed_language(qapp, request):
    translator = QTranslator()
    assert translator.load(str(ROOT / "i18n" / f"{request.param}_auto.qm"))
    qapp.installTranslator(translator)
    yield request.param
    qapp.removeTranslator(translator)


def test_messages_are_shown_in_the_selected_language(installed_language):
    for context, source in SAMPLES:
        shown = translate(context, source)
        assert shown and shown != source, (installed_language, context, source)
        assert not any("а" <= letter.lower() <= "я" for letter in shown)


def test_marker_and_empty_text_are_returned_unchanged(installed_language):
    assert QT_TRANSLATE_NOOP("HistoryEntry", "Создать элемент") == "Создать элемент"
    # An empty source would return the header of the catalog.
    assert translate("HistoryEntry", "") == ""


def test_helper_does_not_load_qt():
    code = (
        "import sys\n"
        "from screph_process.messages import translate\n"
        "assert translate('CVMessages', 'Нет') == 'Нет'\n"
        "assert not any(name.startswith('PySide6') for name in sys.modules)\n"
    )
    subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=ROOT, check=True, timeout=120)
