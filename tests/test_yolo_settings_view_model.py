from gui.yolo_settings_view_model import YoloSettingsViewModel
from vision.yolo import YOLO_MODELS_DIR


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


def test_yolo_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "yolo.use_gpu": True,
            "yolo.models_dir": "D:/Models/YOLO",
            "yolo.autoload": True,
            "yolo.active_segment_model": "yolov8n-seg",
            "yolo.active_detect_model": "yolov8n",
            "yolo.active_pose_model": "yolov8n-pose",
        }
    )

    view_model = YoloSettingsViewModel.load(manager)

    assert view_model.use_gpu is True
    assert view_model.models_dir == "D:/Models/YOLO"
    assert view_model.autoload is True
    assert view_model.active_segment_model == "yolov8n-seg"
    assert view_model.active_detect_model == "yolov8n"
    assert view_model.active_pose_model == "yolov8n-pose"
    assert view_model.to_settings_dict() == {
        "yolo": {
            "use_gpu": True,
            "models_dir": "D:/Models/YOLO",
            "autoload": True,
            "active_segment_model": "yolov8n-seg",
            "active_detect_model": "yolov8n",
            "active_pose_model": "yolov8n-pose",
        }
    }
    assert view_model.to_legacy_config_dict() == {
        "YOLO": {
            "use_gpu": True,
            "models_dir": "D:/Models/YOLO",
            "autoload": True,
            "active_segment_model": "yolov8n-seg",
            "active_detect_model": "yolov8n",
            "active_pose_model": "yolov8n-pose",
        }
    }
    assert manager.calls[0] == ("yolo.use_gpu", False, bool)


def test_yolo_settings_view_model_normalizes_blank_models_dir_and_model_names():
    view_model = YoloSettingsViewModel().from_widget_values(
        use_gpu=True,
        models_dir="   ",
        autoload=True,
        active_segment_model=" yolov8n-seg ",
        active_detect_model="",
        active_pose_model=" yolov8n-pose ",
    )

    assert view_model.models_dir == YOLO_MODELS_DIR
    assert view_model.active_segment_model == "yolov8n-seg"
    assert view_model.active_detect_model == ""
    assert view_model.active_pose_model == "yolov8n-pose"
