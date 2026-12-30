import logging

import pytest

from screph_input import input_log


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    path = tmp_path / "input.log"
    monkeypatch.setenv("SCREPH_INPUT_LOG", str(path))
    monkeypatch.delenv("SCREPH_INPUT_LOG_LEVEL", raising=False)
    monkeypatch.setattr(input_log, "_configured", None)
    loggers = [logging.getLogger(name) for name in input_log._NAMES]
    before = [(logger, logger.level, list(logger.handlers)) for logger in loggers]
    yield path
    for logger, level, handlers in before:
        for handler in list(logger.handlers):
            if handler not in handlers:
                logger.removeHandler(handler)
                handler.close()
        logger.setLevel(level)


@pytest.mark.parametrize("name", ["screph_input.input_devices.wrapper", "screph_input.input_controller"])
def test_module_loggers_of_the_package_reach_the_log_file_once(log_path, name):
    assert input_log.configure_from_environment() == str(log_path)
    logging.getLogger(name).error("release failed")
    assert log_path.read_text(encoding="utf-8").count("release failed") == 1


def test_unavailable_log_never_breaks_a_replay_diagnostic(log_path):
    log_path.mkdir()
    configured = input_log.configure_from_environment()
    logging.getLogger("InputEmulation").info("Input recorded replay diagnostic")
    assert configured is None
