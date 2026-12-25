from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QTabWidget, QVBoxLayout

from ide_interaction.codegen.debugger.launch import build_debug_launch
from ide_interaction.codegen.debugger.sources import DebugSources, action_comment
from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import MonacoEditorHost
from ide_interaction.codegen.editor_host.configuration import MonacoLanguageServiceRegistry
from ide_interaction.codegen.gui.debug_controller import CodeDebugController
from ide_interaction.codegen.navigation.contracts import CodeAnchor, CodeLink, ObjectRef, ObjectCatalog, SourceRange, text_digest
from ide_interaction.codegen.navigation.index import NavigationIndex


class Editor:
    def dispatch_command(self, command):
        pass
    def set_qt_bridge(self, bridge):
        self.bridge = bridge


@pytest.fixture
def debugger(qtbot, tmp_path, monkeypatch):
    import ide_interaction.codegen.editor_host.monaco_host as host_module
    import ide_interaction.codegen.gui.debug_controller as module
    monkeypatch.setattr(host_module, 'build_python_lsp_provider', lambda: None)
    monkeypatch.setattr(MonacoEditorHost, 'is_available', classmethod(lambda cls: True))
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.workspace_tools_tabs = QTabWidget(widget)
    QVBoxLayout(widget).addWidget(widget.workspace_tools_tabs)
    widget._document_store = DocumentStore()
    host = MonacoEditorHost(editor=Editor(), document_store=widget._document_store,
        language_service_registry=MonacoLanguageServiceRegistry())
    host.initialize()
    path = tmp_path / 'demo.py'
    path.write_text('# Read region\nregion = 4\nprint(region)\n', encoding='utf-8')
    host.set_text(path.read_text(), file_path=path, clean=True)
    widget.editor_session_controller = SimpleNamespace(host=host, active_snapshot=host.snapshot, cancel_pending=lambda: None)
    widget._get_active_editor_file_path = lambda: path
    widget._prepare_editor_for_run = lambda path, callback: callback(True)
    widget._file_runner_manager = SimpleNamespace(active_status=lambda: {'is_running': False})
    widget._tasks = SimpleNamespace(any_running=lambda: False)
    widget.runtime_execution_controller = SimpleNamespace(preparing=False, refresh_controls=lambda: None)
    widget.settings_manager = None
    widget._update_generate_button = lambda: None
    ref = ObjectRef('p', 'element', 'region')
    link = CodeLink(ref, CodeAnchor('demo.py', SourceRange(2, 1, 2, 11), text_digest(path.read_text())), 'read', 'python_ast')
    reveals = []
    widget.code_navigation_controller = SimpleNamespace(root=tmp_path,
        index=NavigationIndex(ObjectCatalog('p', ()), (link,)),
        open_debug_location=lambda *args: True, reveal_object=reveals.append)
    monkeypatch.setattr(module, 'build_debug_launch', lambda path, **kw: build_debug_launch(path,
        python_command=(sys.executable,), adapter_command=(sys.executable,), options=kw['options']))
    controller = CodeDebugController(widget)
    yield controller, widget, host, path, reveals
    controller.close()
    qtbot.waitUntil(lambda: not controller.active, timeout=15000)


def test_source_links_require_exact_disk_and_buffer_versions(tmp_path):
    path = tmp_path / 'read.py'
    text = '# Read image\nvalue = 1\n'
    path.write_text(text, encoding='utf-8')
    link = CodeLink(ObjectRef('p', 'element', 'region'), CodeAnchor('read.py', SourceRange(2, 1, 2, 10), text_digest(text)), 'read', 'python_ast')
    sources = DebugSources(tmp_path, NavigationIndex(ObjectCatalog('p', ()), (link,)))
    assert sources.at_line(path, 2, text) == (link,)
    assert sources.at_line(path, 1, text) == ()
    assert sources.at_line(path, 2, text + '# changed') == ()
    path.write_text(text + '# changed', encoding='utf-8')
    assert sources.at_line(path, 2, text) == ()
    assert action_comment(text, 2) == '# Read image'


def test_cancelled_save_cannot_launch_and_duplicate_start_is_ignored(debugger):
    controller, widget, host, path, _ = debugger
    callbacks = []
    widget._prepare_editor_for_run = lambda path, callback: callbacks.append(callback)
    controller.start()
    controller.start()
    assert controller.preparing and len(callbacks) == 1
    controller.stop()
    callbacks[0](True)
    assert controller.session is None


def test_real_session_routes_explicit_canvas_link_and_drains_close(debugger, qtbot):
    pytest.importorskip('debugpy')
    controller, widget, host, path, reveals = debugger
    controller.start()
    qtbot.waitUntil(lambda: controller.frame is not None, timeout=30000)
    assert controller.session.status == 'paused'
    assert controller.panel.links.count() == 1
    controller._reveal_object(controller.panel.links.item(0))
    assert reveals == [ObjectRef('p', 'element', 'region')]
    assert controller.panel.context.toPlainText() == '# Read region'
    assert controller.panel.timeline.count() == 1
    from PySide6.QtGui import QFont, QFontDatabase
    import os
    if os.name == 'nt':
        QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts/segoeui.ttf'))
        controller.panel.setFont(QFont('Segoe UI', 9))
    widget.resize(1080, 480)
    widget.show()
    qtbot.wait(100)
    assert controller.panel.width() > 900 and controller.panel.height() > 300
    artifact = Path('.local/code-debugger-20261027/debug-panel.png')
    artifact.parent.mkdir(parents=True, exist_ok=True)
    assert controller.panel.grab().save(str(artifact.resolve()))
    assert any(d.get('owner') == 'debugger' for d in host.snapshot().decorations)
    callbacks = []
    controller.close(lambda: callbacks.append(True))
    assert not callbacks
    qtbot.waitUntil(lambda: callbacks == [True], timeout=15000)
    assert not controller.active
    assert not any(d.get('owner') == 'debugger' for d in host.snapshot().decorations)


def test_breakpoints_have_editor_markers_and_stale_events_are_rejected(debugger):
    controller, widget, host, path, _ = debugger
    controller.toggle_breakpoint()
    assert controller.breakpoints[str(path)] == {1}
    assert host.snapshot().decorations[0]['options']['glyphMarginClassName'] == 'screph-debug-breakpoint'
    binding = host.bridge.document_binding(host.snapshot().document_id)
    event = host.bridge.handle_event({'type': 'debugBreakpointToggled', 'payload': {**binding, 'line': 2}})
    assert event is not None
    controller._editor_event(event)
    assert controller.breakpoints[str(path)] == {1, 2}
    stale = {**binding, 'version': -1, 'line': 3}
    assert host.bridge.handle_event({'type': 'debugBreakpointToggled', 'payload': stale}) is None
    controller._event(controller.generation - 1, {'kind': 'stack', 'frames': []})
    assert controller.panel.stack.count() == 0


def test_debug_commands_do_not_widen_the_tools_dock(qtbot):
    from PySide6.QtWidgets import QGridLayout

    from ide_interaction.codegen.gui.debug_panel import CodeDebugPanel

    panel = CodeDebugPanel()
    qtbot.addWidget(panel)
    buttons = list(panel.buttons.values())
    grid = panel.findChild(QGridLayout)
    rows = {grid.getItemPosition(grid.indexOf(button))[0] for button in buttons}
    # Two rows of four: one row of eight set the minimum width of the whole
    # tools dock (also while this page is hidden) and clipped the editor.
    assert len(buttons) == 8 and rows == {0, 1}
    one_row = sum(button.sizeHint().width() for button in buttons)
    assert panel.minimumSizeHint().width() < one_row
    # The arguments field does not share its row with the three check boxes.
    panel.resize(500, 400)
    panel.show()
    qtbot.waitExposed(panel)
    assert panel.arguments.geometry().top() > panel.entry.geometry().bottom()
