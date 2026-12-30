"""Opt-in file log of the input library.

SCREPH_INPUT_LOG names a file; every process that inherits it (launcher, scenario, workers)
appends there. SCREPH_INPUT_LOG_LEVEL is DEBUG by default. Evidence only: a failure to open
or write the file never affects input.
"""
import logging
import os
import threading

SESSION = logging.getLogger("InputSession")
_NAMES = ("InputSession", "InputEmulation", "ArduinoHidProtocol", "ArduinoHidTransport",
          "ArduinoSerialInput", "FakerInputProtocol", "WindowsMouseSettings", "screph_input",
          "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary")
_lock = threading.Lock()
_configured = None


def configure_from_environment():
    """Attach one file handler to the library's loggers; safe to call from every owner."""
    global _configured
    path = os.environ.get("SCREPH_INPUT_LOG", "").strip()
    if not path:
        return None
    with _lock:
        if _configured == path:
            return path
        try:
            level = getattr(logging, os.environ.get("SCREPH_INPUT_LOG_LEVEL", "DEBUG").upper(), logging.DEBUG)
            # A deferred open can raise during a device report, outside this setup guard.
            handler = logging.FileHandler(path, encoding="utf-8")
            handler.setFormatter(logging.Formatter(
                "%(asctime)s.%(msecs)03d pid=%(process)d %(threadName)s %(name)s %(levelname)s %(message)s",
                "%Y-%m-%dT%H:%M:%S"))
            handler.setLevel(level)
            for name in _NAMES:
                logger = logging.getLogger(name)
                logger.addHandler(handler)
                if logger.level == logging.NOTSET or logger.level > level:
                    logger.setLevel(level)
            _configured = path
        except Exception:
            return None
    note("input log attached; library file: %s", __file__)
    return path


def note(message, *args, level=logging.INFO, exc_info=None):
    """One session-level record; never raises."""
    try:
        SESSION.log(level, message, *args, exc_info=exc_info)
    except Exception:
        pass
