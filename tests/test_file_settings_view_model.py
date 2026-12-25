from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from settings_modules.tabs.file_settings_tab import FileSettingsTab
from settings_modules.tabs.file_settings_view_model import FileSettingsViewModel


_APP = QApplication.instance() or QApplication([])


class _FakeSettingsManager:
    def __init__(self, values):
        self.values = dict(values)
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append((key, default, expected_type))
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def test_file_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "files.add_timestamp": False,
            "files.timestamp_format": "%H-%M-%S",
            "files.create_subdirs_by_date": True,
            "files.image_format": "jpg",
            "files.jpg_quality": "82",
            "files.initial_save_dir": "C:/ManualProjects",
        }
    )

    view_model = FileSettingsViewModel.load(manager)

    assert view_model.add_timestamp is False
    assert view_model.timestamp_format == "%H-%M-%S"
    assert view_model.create_subdirs_by_date is True
    assert view_model.image_format == "jpg"
    assert view_model.jpg_quality == 82
    assert view_model.initial_save_dir == "C:/ManualProjects"
    assert view_model.to_settings_dict() == {
        "files": {
            "initial_save_dir": "C:/ManualProjects",
            "add_timestamp": False,
            "timestamp_format": "%H-%M-%S",
            "create_subdirs_by_date": True,
            "image_format": "jpg",
            "jpg_quality": 82,
        }
    }
    assert manager.calls[0] == ("files.initial_save_dir", "", str)


def test_file_settings_timestamp_preview_uses_plain_text():
    manager = _FakeSettingsManager({"files.timestamp_format": "<draft&%H>"})
    tab = FileSettingsTab(manager)

    assert tab.timestamp_preview.textFormat() == Qt.TextFormat.PlainText
    assert "screenshot_<draft&" in tab.timestamp_preview.text()

    tab.deleteLater()
    _APP.processEvents()
