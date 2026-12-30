import logging
from pathlib import Path
from types import SimpleNamespace

from vision.model_asset_verification import (
    persist_model_asset_verification_status,
)
from vision.model_settings_access import (
    MODEL_ASSET_VERIFICATION_KEY,
    SAM_AUTOLOAD_KEY,
    SAM_FAST_CHECKPOINT_KEY,
    SAM_MOBILE_CHECKPOINT_KEY,
    SAM_MODELS_DIR_KEY,
    YOLO_ACTIVE_DETECT_MODEL_KEY,
    YOLO_ACTIVE_POSE_MODEL_KEY,
    YOLO_ACTIVE_SEGMENT_MODEL_KEY,
    YOLO_CONFIDENCE_THRESHOLD_KEY,
    YOLO_MAX_DETECTIONS_KEY,
    YOLO_MODELS_DIR_KEY,
    YOLO_NMS_THRESHOLD_KEY,
    YOLO_USE_GPU_KEY,
    SamRuntimeSettings,
    YoloRuntimeSettings,
    load_model_asset_verification_state,
    save_model_asset_verification_status,
    sam_autoload_for_panel,
    save_sam_checkpoint_override,
)
from screen_selector.cv.settings_schema import iter_cv_specs
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.saved = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.saved[key] = value
        return True


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")

    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings save failed")


class _DecliningSettingsManager(_FakeSettingsManager):
    def set_setting(self, key, value):
        self.saved[key] = value
        return False


def test_sam_runtime_settings_load_typed_values_and_paths():
    models_dir = Path("C:/ScrephModels/SAM")
    settings = SamRuntimeSettings.load(
        _FakeSettingsManager(
            {
                SAM_MODELS_DIR_KEY: str(models_dir),
                SAM_AUTOLOAD_KEY: "0",
                SAM_MOBILE_CHECKPOINT_KEY: str(models_dir / "custom_mobile.pt"),
                SAM_FAST_CHECKPOINT_KEY: "",
            }
        ),
        context="unit sam typed",
    )

    assert settings.models_dir == models_dir
    assert settings.autoload is False
    assert settings.checkpoint_path_for_backend("mobile_sam") == (
        models_dir / "custom_mobile.pt"
    )
    assert settings.checkpoint_path_for_backend("fast_sam") == (
        models_dir / "FastSAM-s.pt"
    )


def test_sam_autoload_for_panel_reports_missing_backend_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=None))

    assert sam_autoload_for_panel(panel) is True
    issues = [
        issue for issue in reporter.issues()
        if issue.key == "sam.settings.backend_missing"
    ]
    assert issues
    assert issues[0].reason == "settings_backend_missing"


def test_sam_checkpoint_save_uses_flat_provider_key():
    manager = _FakeSettingsManager()
    checkpoint = Path("C:/ScrephModels/SAM/mobile_sam.pt")

    assert save_sam_checkpoint_override(manager, "mobile_sam", checkpoint)

    assert manager.saved[SAM_MOBILE_CHECKPOINT_KEY] == str(checkpoint.resolve())


def test_yolo_runtime_settings_loads_and_normalizes_models():
    models_dir = "C:/ScrephModels/YOLO"
    settings = YoloRuntimeSettings.load(
        _FakeSettingsManager(
            {
                YOLO_USE_GPU_KEY: 1,
                YOLO_MODELS_DIR_KEY: models_dir,
                YOLO_ACTIVE_DETECT_MODEL_KEY: "yolov8m",
                YOLO_ACTIVE_SEGMENT_MODEL_KEY: "yolov8m",
                YOLO_ACTIVE_POSE_MODEL_KEY: "custom-pose.pt",
                YOLO_CONFIDENCE_THRESHOLD_KEY: "0.7",
                YOLO_NMS_THRESHOLD_KEY: "0.2",
                YOLO_MAX_DETECTIONS_KEY: "42",
            }
        ),
        context="unit yolo typed",
    )

    assert settings.use_gpu is True
    assert settings.models_dir == models_dir
    assert settings.confidence_threshold == 0.7
    assert settings.nms_threshold == 0.2
    assert settings.max_detections == 42
    assert settings.get_loaded_model("detect") == "yolov8m.pt"
    assert settings.get_loaded_model("segment") == "yolov8m-seg.pt"
    assert settings.get_loaded_model("pose") == "custom-pose.pt"
    assert settings.checkpoint_path(settings.get_loaded_model("segment")) == (
        Path(models_dir) / "yolov8m-seg.pt"
    ).resolve()
    explicit = Path("C:/Elsewhere/custom.pt")
    assert settings.checkpoint_path(str(explicit)) == explicit.resolve()


def test_yolo_runtime_settings_reports_invalid_value_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = YoloRuntimeSettings.load(
        _FakeSettingsManager({YOLO_CONFIDENCE_THRESHOLD_KEY: 1.5}),
        context="unit invalid yolo confidence",
    )

    assert settings.confidence_threshold == 0.5
    assert any(
        issue.key == YOLO_CONFIDENCE_THRESHOLD_KEY
        and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )


def test_yolo_runtime_settings_reports_broken_backend_before_defaults():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = YoloRuntimeSettings.load(
        _BrokenSettingsManager(),
        context="unit broken yolo runtime",
    )

    assert settings == YoloRuntimeSettings()
    issue_keys = {issue.key for issue in reporter.issues()}
    assert YOLO_USE_GPU_KEY in issue_keys
    assert YOLO_MAX_DETECTIONS_KEY in issue_keys


def test_cv_model_runtime_files_use_settings_access_boundary():
    paths = [
        Path("screen_selector/cv/panel/mode.py"),
        Path("vision/sam/sam_inference.py"),
        Path("vision/cv_algorithms/yolo_config.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source

    mode_source = Path("screen_selector/cv/panel/mode.py").read_text(
        encoding="utf-8"
    )
    assert '"sam.autoload"' not in mode_source
    assert "'sam.autoload'" not in mode_source


def test_model_asset_verification_state_is_schema_backed_local_state():
    specs = {spec.key: spec for spec in iter_cv_specs()}

    assert MODEL_ASSET_VERIFICATION_KEY in specs
    assert specs[MODEL_ASSET_VERIFICATION_KEY].scope == "local_state"


def test_cv_app_mode_schema_includes_mode_specific_markup_modes_and_defaults():
    specs = {spec.key: spec for spec in iter_cv_specs()}

    assert "gui_automation" in specs["cv.app_mode"].choices
    assert "ground_robotics" not in specs["cv.app_mode"].choices
    assert specs["cv.ground_robotics.default_source_kind"].default == "sensor_bundle"
    assert specs["cv.ground_robotics.trace_level"].choices == ("summary", "detailed")
    assert specs["cv.ground_robotics.require_review_before_export"].default is True


def test_cv_agent_preferences_are_user_booleans_disabled_by_default():
    specs = {spec.key: spec for spec in iter_cv_specs()}
    for key in ("cv.agent.quick_project_context",):
        spec = specs[key]
        assert spec.owner == "screen_selector.cv" and spec.scope == "user"
        assert spec.default is False and spec.value_type is bool
        assert spec.validate(True) is True
        assert spec.validate(False) is False


def test_model_asset_verification_state_persists_by_family_and_asset():
    manager = _FakeSettingsManager()
    status = SimpleNamespace(
        asset_id="yolov5s",
        family="yolo",
        display_name="yolov5s",
        status="broken",
        path="C:/Models/yolov5s.pt",
        verified=False,
        actual_size_mb=1.5,
        expected_size_mb=14.0,
        missing_files=(),
        broken_files=("yolov5s.pt",),
        verification_message="SHA256 mismatch",
        repair_hint="Re-download",
    )

    assert save_model_asset_verification_status(manager, status)

    saved = manager.saved[MODEL_ASSET_VERIFICATION_KEY]
    assert saved["yolo:yolov5s"]["status"] == "broken"
    assert saved["yolo:yolov5s"]["broken_files"] == ["yolov5s.pt"]
    assert saved["yolo:yolov5s"]["verification_message"] == "SHA256 mismatch"


def test_model_asset_update_preserves_records_when_read_fails():
    class Backend(_FakeSettingsManager):
        def get_setting(self, key, default=None, expected_type=None):
            reads.append((key, expected_type))
            if expected_type is not None:
                raise TypeError("cannot decode asset records")
            return default

    reads = []
    backend = Backend()
    status = SimpleNamespace(family="yolo", asset_id="yolov5s")
    reporter = get_settings_issue_reporter()
    reporter.clear()
    try:
        assert save_model_asset_verification_status(backend, status) is False
        assert reads == [(MODEL_ASSET_VERIFICATION_KEY, dict)]
        assert backend.saved == {}
        issue, = reporter.issues()
        assert (issue.key, issue.reason) == (MODEL_ASSET_VERIFICATION_KEY, "read_failed")
    finally:
        reporter.clear()


def test_model_asset_verification_state_loads_empty_state_by_default():
    assert load_model_asset_verification_state(_FakeSettingsManager()) == {}


def test_model_asset_verification_helper_logs_declined_save(caplog):
    manager = _DecliningSettingsManager()
    status = SimpleNamespace(
        asset_id="yolov5s",
        family="yolo",
        display_name="yolov5s",
        status="valid",
        path="C:/Models/yolov5s.pt",
        verified=True,
        actual_size_mb=14.0,
        expected_size_mb=14.0,
        missing_files=(),
        broken_files=(),
        verification_message="SHA-256 verified",
        repair_hint="",
    )
    test_logger = logging.getLogger("tests.model_asset_verification")

    with caplog.at_level(logging.ERROR, logger=test_logger.name):
        ok = persist_model_asset_verification_status(
            manager,
            status,
            context="unit-test",
            asset_label="yolov5s",
            log=test_logger,
        )

    assert not ok
    assert "Failed to persist yolo model asset verification" in caplog.text
    assert MODEL_ASSET_VERIFICATION_KEY in manager.saved


def test_vision_model_settings_do_not_depend_on_screen_selector_package():
    paths = [
        Path("vision/model_settings_defaults.py"),
        Path("vision/model_settings_access.py"),
        Path("vision/sam/sam_inference.py"),
        Path("vision/cv_algorithms/yolo_config.py"),
    ]

    for path in paths:
        assert "screen_selector" not in path.read_text(encoding="utf-8")

    defaults_source = Path("vision/model_settings_defaults.py").read_text(
        encoding="utf-8"
    )
    assert "settings_core" not in defaults_source
