from types import SimpleNamespace

import pytest

from application_test_lab.guided_tour.scenario import load, select
from application_test_lab.guided_tour.project_code_evidence import owned_file, verify_unchanged


def test_canvas_and_code_are_independent_demonstrations_with_no_synthetic_program():
    story = load(chapter='canvas_project')
    steps, visible = select(story, 'chapter', 'canvas_project', 'connected')
    identities = [step['id'] for step in steps]
    assert len(identities) == 10 and identities[-1] == 'GT-052'
    assert visible == set(identities)
    story = load(chapter='project_code')
    steps, visible = select(story, 'chapter', 'project_code', 'connected')
    assert [step['id'] for step in steps] == [
        'GT-601', 'GT-602', 'GT-603', 'GT-608', 'GT-604', 'GT-609',
        'GT-610', 'GT-611', 'GT-612', 'GT-605', 'GT-606', 'GT-607']
    assert visible == {step['id'] for step in steps}
    assert {step['action'] for step in steps} == {'project_code_panel'}
    assert not {'prepare_program', 'run_program'} & {step['action'] for step in steps}


def test_canvas_preparation_keeps_all_existing_narration():
    from application_test_lab.narration import asset_root, narration_asset
    from application_test_lab.demonstration_speech import step_speech, result_speech

    if not (asset_root() / "manifest.json").is_file():
        pytest.skip("the prepared narration recordings are not part of the source tree")
    steps = load(chapter='canvas_project')['steps'][:10]
    assert [step['id'] for step in steps] == [
        'GT-010', 'GT-020', 'GT-021', 'GT-022', 'GT-025', 'GT-026',
        'GT-030', 'GT-031', 'GT-050', 'GT-052']
    for step in steps:
        assert narration_asset(step_speech(step)).is_file()
        assert narration_asset(result_speech(step)).is_file()


def test_missing_codegen_connection_blocks_before_composer_or_generation(monkeypatch):
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    from ide_interaction.codegen.agent_core import workspace_actions

    monkeypatch.setattr(workspace_actions, 'get_codegen_llm_status',
                        lambda **_: dict(available=False, details='Не выбрана модель'))
    evidence = []
    tour = SimpleNamespace(selector=SimpleNamespace(settings_manager=object()),
                           parameters={'code_response_mode': 'record'},
                           _add_evidence=lambda **row: evidence.append(row))
    chapter = ProjectCodeChapter(tour)
    chapter.widget = object()  # Any access to the composer would fail.
    with pytest.raises(PrerequisiteUnavailable, match='Не выбрана модель'):
        next(chapter.generate())
    assert evidence == [dict(agent_dispatched=False, reason='Не выбрана модель')]
    assert chapter.workers == []


def test_project_code_returns_to_actual_editor_after_agent_window_change(qtbot):
    from PySide6.QtWidgets import QApplication, QWidget
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter

    editor, selector = QWidget(), QWidget()
    qtbot.addWidget(editor)
    qtbot.addWidget(selector)
    editor.show()
    selector.show()
    selector.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is selector)

    tour = SimpleNamespace(
        timing=SimpleNamespace(feedback=0.05),
        _wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate),
        _settle=lambda _seconds: SimpleNamespace(predicate=lambda: True),
    )
    chapter = ProjectCodeChapter(tour)
    chapter.window = editor
    restoring = chapter._return_to_code_window()
    activation = next(restoring)
    qtbot.waitUntil(activation.predicate)
    assert QApplication.activeWindow() is editor
    assert next(restoring).predicate()
    with pytest.raises(StopIteration):
        next(restoring)


def test_project_code_results_expose_canvas_and_leave_owned_editor_hidden(qtbot):
    from PySide6.QtWidgets import QApplication, QWidget
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter

    selector, editor = QWidget(), QWidget()
    qtbot.addWidget(selector)
    qtbot.addWidget(editor)
    selector.show()
    editor.show()
    editor.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)

    tour = SimpleNamespace(
        selector=selector, host=editor,
        timing=SimpleNamespace(feedback=0.05),
        _wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate),
        _settle=lambda _seconds: SimpleNamespace(predicate=lambda: True),
    )
    tour.set_host = lambda host: setattr(tour, 'host', host)
    chapter = ProjectCodeChapter(tour)
    chapter.window = editor
    returning = chapter._return_to_canvas_for_results()
    ready = next(returning)
    qtbot.waitUntil(ready.predicate)
    assert tour.host is selector and not editor.isVisible()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is selector)
    assert next(returning).predicate()
    with pytest.raises(StopIteration):
        next(returning)


def test_project_code_blocks_missing_python_runtime_before_agent_dispatch(tmp_path, monkeypatch):
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    from ide_interaction.codegen.agent_core import workspace_actions
    from llm.core import execution_policy
    from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
    from screen_selector.selector.persistence import project_python_environment_adapter as environment

    monkeypatch.setattr(workspace_actions, 'get_codegen_llm_status',
                        lambda **_: {'available': True})
    monkeypatch.setattr(execution_policy, 'current_execution_policy', lambda: None)
    monkeypatch.setattr(environment, 'project_python_command_for_path', lambda _path: None)

    def missing_runtime(*_args):
        raise RuntimeDependencyServiceError('not ready')

    monkeypatch.setattr(RuntimeDependencyService, 'python_command_for_component',
                        missing_runtime)
    tour = SimpleNamespace(
        selector=SimpleNamespace(settings_manager=object()),
        parameters={'script_runtime_path': '', 'code_response_mode': 'record'},
        _choose_widget=lambda *_args: pytest.fail('Agent UI must not be reached'),
    )
    chapter = ProjectCodeChapter(tour)
    chapter.entry = tmp_path / 'main.py'
    chapter.widget = object()
    with pytest.raises(PrerequisiteUnavailable, match='script.runtime не готов'):
        next(chapter.generate())
    assert not chapter.entry.exists()


def test_agent_evidence_rejects_escaped_and_modified_materials(tmp_path):
    from application_test_lab.guided_tour.io_utils import digest

    root = tmp_path / 'project'
    root.mkdir()
    source = root / 'source.json'
    source.write_bytes(b'{}')
    hashes = {'source.json': digest(source.read_bytes())}
    verify_unchanged(root, hashes)
    source.write_bytes(b'{"modified": true}')
    with pytest.raises(AssertionError, match='изменили исходный'):
        verify_unchanged(root, hashes)
    outside = tmp_path / 'outside.json'
    outside.write_bytes(b'{}')
    with pytest.raises(AssertionError, match='вне проекта'):
        owned_file(root, '../outside.json')


@pytest.mark.parametrize('multiline', [False, True])
def test_file_dialog_paste_replaces_text_in_one_edit(qtbot, multiline):
    from contextlib import nullcontext
    from PySide6.QtWidgets import QLineEdit, QPlainTextEdit
    from application_test_lab.guided_tour.steps_canvas import CanvasSteps

    editor = QPlainTextEdit() if multiline else QLineEdit()
    qtbot.addWidget(editor)
    if multiline:
        editor.setPlainText('previous')
    else:
        editor.setText('previous')
    editor.show()
    edits = []
    editor.textChanged.connect(lambda *_: edits.append(True))
    tour = SimpleNamespace(
        host=editor, _point=lambda *_: iter(()), _settle=lambda *_: None,
        cancel_requested=False,
        timing=SimpleNamespace(before_click=0, click_hold=0, feedback=0),
        cursor=SimpleNamespace(click_pulse=lambda: None, plan_action=lambda *_args, **_kwargs: None,
                               intent=lambda *_args, **_kwargs: nullcontext()))
    paths = '"C:/Учебный проект/first.png" "C:/Учебный проект/second.png"'
    list(CanvasSteps._paste_widget(tour, editor, paths))
    assert (editor.toPlainText() if multiline else editor.text()) == paths
    assert len(edits) == 1


def test_project_file_tour_opens_nested_files_after_async_tree_loading(qtbot, tmp_path, monkeypatch):
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter
    from application_test_lab.guided_tour.steps_canvas import CanvasSteps
    from ide_interaction.codegen.gui.explorer.file_explorer_widget import FileExplorerWidget

    monkeypatch.setenv('SCREPH_CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.setattr(FileExplorerWidget, '_SHARED_LOCAL_STATE', None)
    monkeypatch.setattr(FileExplorerWidget, '_LOCAL_STATE_FACTORY', None)
    root = tmp_path / 'project'
    paths = [root / name for name in (
        'canvas.json', 'SCREPH_SOURCE_PROJECT/canvas.json',
        'SCREPH_SOURCE_PROJECT/artifacts/cv/results.json',
        'cv_methods/method/pipeline.py')]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}', encoding='utf-8')
    for number in range(30):
        (root / f'a{number:02}.txt').write_text('sibling', encoding='utf-8')
    explorer = FileExplorerWidget()
    qtbot.addWidget(explorer)
    explorer.resize(640, 360)
    explorer.set_root_path(root)
    explorer.show()
    # The real chapter awaits Monaco/startup before touring the tree. Keep
    # this fixture's root sorting out of the nested-folder expansion assertion.
    qtbot.waitUntil(lambda: explorer._model.rowCount(explorer._view.rootIndex()) == 33)
    opened = []
    explorer.file_open_requested.connect(opened.append)
    tour = CanvasSteps()
    tour.host = explorer
    tour.timing = SimpleNamespace(pointer_move=0, feedback=0, result_hold=0, scroll=0)
    tour.parameters = dict(reduced_motion=True)
    tour.overlay = SimpleNamespace(avoid=lambda *_: None)
    from PySide6.QtCore import QPointF
    tour.cursor = SimpleNamespace(position=QPointF(), point=lambda *args, **kwargs: 0,
                                  freeze=lambda: None, finish_point=lambda: None,
                                  click_pulse=lambda: None)
    def settle(*_):
        qtbot.wait(20)
        return (lambda: True), 'settled', 1
    tour._settle = settle
    def wait(predicate, message, seconds=10):
        try:
            qtbot.waitUntil(predicate, timeout=round(min(seconds, 5) * 1000))
        except Exception as exc:
            selected = explorer._model.filePath(explorer._view.currentIndex())
            raise AssertionError(f'{message}; opened={opened}; selected={selected}') from exc
    tour._wait = wait
    tour._add_evidence = lambda **_: None
    chapter = ProjectCodeChapter(tour)
    chapter.root = root
    chapter.widget = SimpleNamespace(file_explorer=explorer, editor_session_controller=SimpleNamespace(
        is_bound_to_path=lambda path: bool(opened) and opened[-1] == path))
    for path in paths:
        list(chapter.show_file(path))
    assert opened == paths
