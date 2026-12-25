"""Fresh-process regressions for the native documentation startup boundary."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import textwrap


ROOT = Path(__file__).resolve().parents[1]


def _run_native(script: str) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        cwd=ROOT, text=True, capture_output=True, timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Qt WebEngine seems to be initialized from a plugin" not in result.stderr
    assert "Attribute Qt::AA_ShareOpenGLContexts must be set before" not in result.stderr
    return result


def test_documentation_preload_needs_no_application_or_codegen_runtime():
    _run_native("""
        import sys
        from gui.docs.web_startup import (
            documentation_webengine_available, preload_documentation_webengine,
        )
        from PySide6.QtCore import QCoreApplication, Qt
        assert not documentation_webengine_available()
        assert preload_documentation_webengine()
        assert documentation_webengine_available()
        assert QCoreApplication.instance() is None
        assert QCoreApplication.testAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        assert not any(name.startswith('ide_interaction') for name in sys.modules)
        assert 'optional_features.codegen' not in sys.modules
    """)


def test_missing_native_runtime_returns_false_and_logs():
    _run_native("""
        import logging
        import sys
        import gui.docs.web_startup as startup
        from PySide6.QtCore import QCoreApplication
        messages = []
        class Capture(logging.Handler):
            def emit(self, record):
                messages.append(record.getMessage())
        log = logging.getLogger('missing-documentation-runtime')
        log.addHandler(Capture())
        sys.modules['PySide6.QtWebEngineCore'] = None
        assert not startup.preload_documentation_webengine(logger=log)
        assert not startup.documentation_webengine_available()
        assert QCoreApplication.instance() is None
        assert messages == ['Cannot initialize documentation WebEngine; offline help remains available']
        assert 'PySide6.QtWebEngineWidgets' not in sys.modules
    """)


def test_late_call_never_imports_webengine():
    _run_native("""
        import builtins
        import sys
        import gui.docs.web_startup as startup
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication([])
        original_import = builtins.__import__
        def forbid_native(name, *args, **kwargs):
            assert not name.startswith('PySide6.QtWebEngine'), name
            return original_import(name, *args, **kwargs)
        builtins.__import__ = forbid_native
        assert not startup.preload_documentation_webengine()
        assert 'PySide6.QtWebEngineCore' not in sys.modules
        assert 'PySide6.QtWebEngineWidgets' not in sys.modules
    """)


def test_application_preloads_documentation_before_voice_and_application_creation():
    """Execute the actual composition-root startup slice without its services."""
    module = ast.parse((ROOT / "gui/app.py").read_text(encoding="utf-8"))
    application = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "Application")
    constructor = next(node for node in application.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    start = next(i for i, node in enumerate(constructor.body) if isinstance(node, ast.ImportFrom) and node.module == "gui.docs.web_startup")
    end = next(i for i, node in enumerate(constructor.body) if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == "create_application")
    startup = ast.Module(body=constructor.body[start:end + 1], type_ignores=[])
    source = ast.unparse(startup)
    _run_native(textwrap.dedent("""
        import logging
        import sys
        from types import ModuleType, SimpleNamespace
        from gui.docs.web_startup import documentation_webengine_available
        from PySide6.QtCore import QCoreApplication, Qt
        from PySide6.QtWidgets import QApplication
        calls = []
        voice = ModuleType('voice_control.screph_integration.chatgpt_voice')
        def preload_voice():
            assert documentation_webengine_available()
            assert QCoreApplication.instance() is None
            calls.append('voice')
            return True
        voice.preload_chatgpt_voice_transport = preload_voice
        sys.modules[voice.__name__] = voice
        def create_application(args):
            assert documentation_webengine_available()
            assert QCoreApplication.instance() is None
            calls.append('application')
            return QCoreApplication(args)
        self = SimpleNamespace()
        logger = logging.getLogger('documentation-startup-order')
        args = []
    """) + "\n" + source + "\nassert self.documentation_webengine_available\nassert calls == ['voice', 'application']\n")
