import logging
import logging_config
import shutil
from pathlib import Path
from uuid import uuid4

from logging_config import configure_library_logger_levels, ensure_log_file_parent_dir


def test_ensure_log_file_parent_dir_creates_missing_directories():
    temp_root = (Path.cwd() / f"tmp_logging_config_{uuid4().hex}").resolve()
    log_path = temp_root / "nested" / "logs" / "app.log"

    try:
        ensure_log_file_parent_dir(log_path)
        assert log_path.parent.exists()
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def test_logging_config_exports_only_current_entrypoints():
    assert hasattr(logging_config, "setup_logging")
    assert hasattr(logging_config, "ensure_logging_configured")
    assert not hasattr(logging_config, "configure_logging")


def test_configure_library_logger_levels_suppresses_noisy_network_loggers():
    logging.getLogger("httpx").setLevel(logging.DEBUG)
    logging.getLogger("httpcore").setLevel(logging.DEBUG)
    logging.getLogger("openai").setLevel(logging.DEBUG)
    logging.getLogger("LiteLLM").setLevel(logging.DEBUG)
    logging.getLogger("LiteLLM Proxy").setLevel(logging.DEBUG)
    logging.getLogger("LiteLLM Router").setLevel(logging.DEBUG)

    configure_library_logger_levels()

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
    assert logging.getLogger("openai").level == logging.WARNING
    assert logging.getLogger("LiteLLM").level == logging.WARNING
    assert logging.getLogger("LiteLLM Proxy").level == logging.WARNING
    assert logging.getLogger("LiteLLM Router").level == logging.WARNING


def test_sequence_logging_flag_filters_only_dedicated_diagnostics(monkeypatch):
    monkeypatch.setattr(logging_config, "SCREEN_SELECTOR_LOGGING", True)
    monkeypatch.setattr(logging_config, "SEQUENCE_LOGGING", False)
    module_filter = logging_config.GlobalModuleFilter()

    assert not module_filter.is_enabled_for_logger(
        "screen_selector.cv.sequence_runtime"
    )
    assert module_filter.is_enabled_for_logger(
        "screen_selector.cv.sequences.adapters.execution"
    )
    assert module_filter.is_enabled_for_logger(
        "screen_selector.cv.panel.video_workspace"
    )

    monkeypatch.setattr(logging_config, "SEQUENCE_LOGGING", True)

    assert module_filter.is_enabled_for_logger(
        "screen_selector.cv.sequence_runtime"
    )


def test_canvas_logging_flag_filters_canvas_diagnostics(monkeypatch):
    monkeypatch.setattr(logging_config, "SCREEN_SELECTOR_LOGGING", True)
    monkeypatch.setattr(logging_config, "CANVAS_LOGGING", False)
    module_filter = logging_config.GlobalModuleFilter()

    assert not module_filter.is_enabled_for_logger(
        "screen_selector.canvas_runtime"
    )
    assert not module_filter.is_enabled_for_logger(
        "screen_selector.selector.application.canvas.projection.hub"
    )
    assert not module_filter.is_enabled_for_logger(
        "screen_selector.selector.ui.canvas.controller"
    )
    assert module_filter.is_enabled_for_logger(
        "screen_selector.selector.ui.canvas.controller",
        logging.WARNING,
    )
    assert module_filter.is_enabled_for_logger(
        "screen_selector.cv.sequence_runtime"
    )

    monkeypatch.setattr(logging_config, "CANVAS_LOGGING", True)

    assert module_filter.is_enabled_for_logger(
        "screen_selector.canvas_runtime"
    )
