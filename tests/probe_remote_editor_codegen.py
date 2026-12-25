"""A separate native Monaco owner for the finite broker integration test."""
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

root = Path(sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QWidget, QTabBar
from ide_interaction.codegen import agent_runtime
from ide_interaction.codegen.editor_host import monaco_host
from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.gui.editor_session_controller import CodegenEditorSessionController
from ide_interaction.codegen.navigation import session_transport as navigation
from ide_interaction.codegen.editor_documents.session_transport import EditorSessionServer

app = QApplication([])
agent_runtime.CODEGEN_INSTANCES_DIR = root / 'instances'
paths = SimpleNamespace(session_dir=root / 'session', action_requests_dir=root / 'session/action_requests')
navigation.build_codegen_session_paths = lambda session: paths
monaco_host.build_python_lsp_provider = lambda: None
instance = agent_runtime.create_codegen_instance(session_id='editor_session', context_path=str(root / 'context.json'),
                                                 shutdown_request_path=str(root / 'shutdown.json'))
agent_runtime.register_codegen_instance(instance)
widget, store = QWidget(), DocumentStore()
editor = MonacoEditorWidget(widget)
editor.view.resize(700, 450)
editor.view.show()
errors = []
controller = CodegenEditorSessionController(parent=widget, editor=editor, document_tabs=QTabBar(widget),
    document_store=store, default_projects_dir=root, translate=lambda text: text,
    on_active_document=lambda snapshot: None, set_status=lambda *args, **kwargs: None,
    select_explorer_path=lambda path: None)
controller._show_error = errors.append
client = None
try:
    controller.initialize()
    deadline = time.monotonic() + 15
    while not controller.host.bridge.is_ready:
        app.processEvents()
        if time.monotonic() > deadline:
            raise RuntimeError('native Monaco startup timeout')
        time.sleep(.01)
    controller.open_path(root / 'owned.py')
    client = navigation.NavigationSessionClient(session_id='editor_session', workspace=root,
        project_id='editor_project', parent=widget, instance_reference=instance.reference())
    client.editor_documents = EditorSessionServer(client, controller.agent_documents)
    (root / 'ready.json').write_text(json.dumps(instance.reference()), encoding='utf-8')
    deadline = time.monotonic() + 50
    while not (root / 'stop').exists() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert not errors, errors
finally:
    if client is not None:
        client.close()
    controller.cancel_pending()
    controller.host.checkpoints.cancel_all()
    controller.close_language_services()
    editor.view.close()
    widget.close()
    app.processEvents()
    agent_runtime.unregister_codegen_instance(instance)
