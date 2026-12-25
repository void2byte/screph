from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal

from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.demo_playback import DemonstrationPlayback
from application_test_lab.model_budget import ModelLimits
from application_test_lab.model_preferences import ModelLimitsPreferences
from gui.demonstration_settings import DemonstrationSettingsGroup


def test_retranslation_keeps_asset_inventory_out_of_language_delivery(qtbot, monkeypatch):
    calls = []
    missing = []

    def inventory():
        calls.append(True)
        return tuple(missing)

    monkeypatch.setattr('gui.demonstration_settings.missing_demo_assets', inventory)
    group = DemonstrationSettingsGroup()
    qtbot.addWidget(group)
    group.show()
    before = len(calls)
    group.retranslate_ui()
    group.retranslate_ui()
    assert len(calls) == before
    assert group.run_button.isEnabled()

    missing.append('audio removed after the last inventory')
    selected = []
    group.run_requested.connect(selected.append)
    qtbot.mouseClick(group.run_button, Qt.MouseButton.LeftButton)
    assert len(calls) > before
    assert selected == []
    assert not group.run_button.isEnabled()


def test_general_settings_selected_all_and_missing_assets(qtbot, monkeypatch):
    monkeypatch.setattr('gui.demonstration_settings.missing_demo_assets', lambda: ())
    group = DemonstrationSettingsGroup()
    qtbot.addWidget(group)
    group.show()
    assert group.selected_ids() == ('demo.program-overview',)
    video_row = next(i for i, demo in enumerate(DEMONSTRATIONS) if demo.scenario_id == 'demo.video-import')
    group.demo_list.item(video_row).setCheckState(Qt.CheckState.Checked)
    group.retranslate_ui()
    selected = []
    group.run_requested.connect(selected.append)
    qtbot.mouseClick(group.run_button, Qt.MouseButton.LeftButton)
    assert selected == [('demo.program-overview', 'demo.video-import')]
    group.all_demos.setChecked(True)
    assert not group.demo_list.isEnabled()
    qtbot.mouseClick(group.run_button, Qt.MouseButton.LeftButton)
    assert selected[-1] == tuple(d.scenario_id for d in DEMONSTRATIONS)
    group.all_demos.setChecked(False)
    assert group.selected_ids() == selected[0]
    group.set_playback_state(True, 'Playing')
    assert not group.run_button.isEnabled()
    assert group.stop_button.isVisible()
    stopped = []
    group.stop_requested.connect(lambda: stopped.append(True))
    qtbot.mouseClick(group.stop_button, Qt.MouseButton.LeftButton)
    assert stopped == [True]
    group.set_playback_state(False, '')
    for i in range(group.demo_list.count()):
        group.demo_list.item(i).setCheckState(Qt.CheckState.Unchecked)
    assert not group.run_button.isEnabled()
    group.all_demos.setChecked(True)
    monkeypatch.setattr('gui.demonstration_settings.missing_demo_assets', lambda: ('audio',))
    group.refresh()
    assert not group.run_button.isEnabled()
    assert 'установщик' in group.status.text()


class Controller(QObject):
    event_received = Signal(object)
    report_saved = Signal(object, str)
    error_received = Signal(str)
    process_finished = Signal(int)
    instances = []

    def __init__(self, settings, *, session_root, parent):
        super().__init__(parent)
        self.settings, self.session_root = settings, session_root
        self.session = SimpleNamespace(is_process_running=False, terminate=self.terminate)
        self.shutdown_calls = self.terminate_calls = 0
        self.instances.append(self)

    def run(self, plan):
        self.plan = plan
        self.session.is_process_running = True

    def shutdown(self):
        self.shutdown_calls += 1

    def terminate(self):
        self.terminate_calls += 1

    def finish(self, status='passed', exit_code=0):
        self.report_saved.emit({'status': status}, str(self.session_root / 'report.json'))
        self.session.is_process_running = False
        self.process_finished.emit(exit_code)


@pytest.fixture
def playback(qapp, tmp_path, monkeypatch):
    class ReadyNarration(QObject):
        progress = Signal(int, int)
        finished = Signal(object)
        busy = False

        def start(self, scenario_ids=None, *, include_launch_notice=True, script_documents=None, locale="ru-RU"):
            self.script_documents = script_documents
            self.finished.emit(SimpleNamespace(ok=True))

        def cancel(self):
            pass

    Controller.instances = []
    monkeypatch.setattr('application_test_lab.narration_preparation.NarrationPreparation', ReadyNarration)
    monkeypatch.setattr('application_test_lab.demo_playback.TestLabController', Controller)
    monkeypatch.setattr('application_test_lab.demo_playback.get_project_root', lambda: tmp_path)
    prefs = ModelLimitsPreferences(tmp_path / 'limits.json')
    from application_test_lab.demo_authoring import ScriptStore
    player = DemonstrationPlayback(qapp, preferences=prefs,
        notice_preferences=SimpleNamespace(should_show=lambda: False), script_store=ScriptStore(tmp_path / 'scripts'))
    yield player
    player.close()
    player.deleteLater()


def test_direct_playback_plan_busy_lifecycle_and_fresh_session(qtbot, qapp, playback):
    before = set(qapp.topLevelWidgets())
    playback.start(['demo.video-import', 'demo.canvas-project'], None)
    controller = playback.controller
    assert playback.busy
    assert controller.plan.scenario_ids == ('demo.canvas-project', 'demo.video-import')
    assert set(qapp.topLevelWidgets()) == before  # No manager window was constructed.
    for parameters in controller.plan.parameters.values():
        assert parameters['video'] is False
        assert parameters['show_hints'] is False
        assert parameters['narration_enabled'] is True
    playback.start(['demo.cv-methods'], None)
    assert len(Controller.instances) == 1
    controller.event_received.emit({'event': 'scenario_started', 'scenario_id': 'demo.video-import'})
    assert '2 из 2' in playback.message
    controller.report_saved.emit({'status': 'passed'}, 'report.json')
    qtbot.waitUntil(lambda: controller.shutdown_calls == 1)
    assert playback.busy  # Still own child until it exits.
    controller.finish()
    assert not playback.busy
    assert 'завершены' in playback.message
    playback.start(['demo.cv-methods'], None)
    assert playback.controller.session_root != controller.session_root


def test_playback_snapshots_the_character_preference_until_the_next_launch(playback, tmp_path):
    from application_test_lab.demonstration_preferences import DemonstrationPreferences
    from settings_modules.settings_manager import SettingsManager
    settings = SettingsManager(str(tmp_path / 'settings.json'))
    preference = DemonstrationPreferences(settings)
    playback.start(['demo.canvas-project', 'demo.video-import'], settings)
    controller = playback.controller
    assert all(p['character_enabled'] for p in controller.plan.parameters.values())
    assert preference.set_character_enabled(False)
    assert all(p['character_enabled'] for p in controller.plan.parameters.values())
    controller.finish()
    playback.start(['demo.canvas-project', 'demo.video-import'], settings)
    assert all(not p['character_enabled'] for p in playback.controller.plan.parameters.values())
    playback.controller.finish()


def test_saved_authoring_document_is_used_by_direct_playback_and_audio_preflight(playback):
    import json
    from application_test_lab.demo_authoring import default_scene, empty_script
    from application_test_lab.demo_script_catalog import scene_cards
    identity = 'demo.canvas-project'
    card = scene_cards(identity)[1]
    document = empty_script(identity)
    document['scenes'][card.key] = default_scene(card)
    document['scenes'][card.key]['speech_text'] = 'Сохранённая речевая версия разработчика.'
    playback.script_store.save(document)
    playback.start([identity], None)
    assert playback._narration_preparation.script_documents == {identity: document}
    assert json.loads(playback.controller.plan.parameters[identity]['demo_script']) == document


def test_stop_and_app_exit_only_stop_owned_session(playback):
    playback.start(['demo.canvas-project'], None)
    controller = playback.controller
    playback.stop()
    assert controller.shutdown_calls == 1 and playback.busy
    playback.close()
    # Closing the app requests graceful shutdown and waits for its owned child.
    # It must not turn an already requested Stop into forced termination.
    assert controller.shutdown_calls == 1 and controller.terminate_calls == 0
    assert playback.busy
    controller.finish('cancelled')
    assert not playback.busy and 'остановлены' in playback.message


def test_late_shutdown_does_not_stop_next_run(qtbot, playback):
    playback.start(['demo.canvas-project'], None)
    old = playback.controller
    old.finish()
    playback.start(['demo.canvas-project'], None)
    current = playback.controller
    qtbot.wait(1)
    assert current.shutdown_calls == 0


def test_reviewed_limits_persist_for_next_playback(playback):
    from dataclasses import asdict
    playback.start(['demo.canvas-project'], None)
    controller = playback.controller
    limits = replace(ModelLimits(), enabled=False)
    controller.event_received.emit({'event': 'model_usage', 'usage': {
        'reviews': [{'action': 'continue'}], 'limits': asdict(limits)}})
    controller.finish()
    playback.start(['demo.canvas-project'], None)
    assert playback.controller.plan.model_limits == limits


def test_launch_failure_recovers_and_unknown_id_does_not_launch(playback, monkeypatch):
    playback.start(['unknown'], None)
    assert not Controller.instances
    def fail(_self, _plan):
        raise OSError('missing runtime')
    monkeypatch.setattr(Controller, 'run', fail)
    playback.start(['demo.canvas-project'], None)
    assert not playback.busy and playback.controller is None
    assert 'missing runtime' in playback.message


def test_empty_startup_import_error_is_visible_and_logged(playback, monkeypatch, caplog):
    def fail(*_args):
        raise ImportError()

    monkeypatch.setattr('application_test_lab.runtime_commands.script_python', fail)
    playback.start(['demo.program-overview'], None)
    assert not playback.busy and playback.controller is None
    assert 'ImportError' in playback.message
    assert 'Отчёт:' not in playback.message
    assert any(record.exc_info and record.exc_info[0] is ImportError for record in caplog.records)
