from ui_common.combobox import combo_item_enabled, set_combo_item_enabled
from types import SimpleNamespace

import pytest


def test_setup_route_registered_with_narration_and_all_scene_texts():
    from application_test_lab.demonstration_speech import russian_speech_text
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.narration import normalized_text
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.setup_tour.content import SCENES
    from application_test_lab.setup_tour.navigation import SetupNavigation

    route = "demo.setup-models-accounts"
    assert DEMONSTRATIONS[1].scenario_id == route
    plan = demo_plan([route], {})
    assert plan.parameters[route]["narration_enabled"]
    assert not plan.parameters[route]["show_hints"]
    texts = set(source_texts().values())
    assert all(russian_speech_text(scene.speech_text) in texts for scene in SCENES)
    assert all(scene.speech_text for scene in SCENES)
    assert set(SetupNavigation._SURFACES) == {scene.surface for scene in SCENES}


def test_setup_catalogue_uses_authored_speech_instead_of_visible_copy(monkeypatch):
    import application_test_lab.setup_tour.content as setup_content
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.demo_scenes import scene

    item = scene("voice", "Title", "Unique visible setup instruction 9b6e",
                 speech_text="Unique spoken setup instruction 9b6e")
    monkeypatch.setattr(setup_content, "SCENES", (item,))

    texts = set(source_texts().values())
    assert item.speech_text in texts
    assert item.narration not in texts


def test_processing_setup_points_to_narrated_scope_and_run_controls():
    from application_test_lab.setup_tour.navigation import SetupNavigation

    mode, scope, run = object(), object(), object()
    navigation = object.__new__(SetupNavigation)
    navigation.selector = SimpleNamespace(cv_panel_widget=SimpleNamespace(
        single_method_box=mode, apply_to_full_image_chk=scope, apply_now_btn=run))
    targets = []

    def workspace():
        yield "workspace-ready"

    def processing():
        yield "processing-ready"

    def point(widget):
        targets.append(widget)
        yield "point"

    navigation._show_workspace = workspace
    navigation._show_processing = processing
    navigation._point = point
    assert list(navigation.show("cv_work")) == [
        "workspace-ready", "processing-ready", "point", "point", "point"]
    assert targets == [mode, scope, run]


def test_setup_route_restores_expansion_and_secret_visibility_before_navigation(monkeypatch):
    from application_test_lab.setup_tour import navigation
    events = []
    group = SimpleNamespace(setChecked=lambda value: events.append(("checked", value)))
    section = SimpleNamespace(set_expanded=lambda value: events.append(("expanded", value)))
    secret = SimpleNamespace(setEchoMode=lambda value: events.append(("echo", value)))
    # A tiny mapping substitute permits unhashable stand-ins without a GUI.
    class Pairs:
        def __init__(self, pairs):
            self.pairs = pairs
        def items(self):
            return self.pairs
    obj = object.__new__(navigation.SetupNavigation)
    obj._expansion_state = Pairs([(group, ("checked", False)), (section, ("expanded", False))])
    obj._echo_modes = Pairs([(secret, 7)])
    obj._popup_combo = None
    monkeypatch.setattr(navigation, "isValid", lambda _obj: True)
    monkeypatch.setattr(navigation.OverviewNavigation, "close", lambda _self: events.append(("navigation",)))
    obj.close()
    assert events == [("checked", False), ("expanded", False), ("echo", 7), ("navigation",)]


def test_setup_scene_prepares_page_before_audio_then_moves_during_spoken_text(
    monkeypatch, tmp_path,
):
    import application_test_lab.program_overview.execution as playback
    from application_test_lab import narration
    from application_test_lab.demo_scenes import scene

    events = []

    class Recording:
        def __init__(self, *_args, **_kwargs):
            pass

        def start_step(self, *_args, **_kwargs):
            events.append("record")

        def end_step(self):
            events.append("step-end")

        def close(self):
            pass

    class Presentation:
        def __init__(self, *_args):
            self.cursor = object()
            self.overlay = SimpleNamespace(badge=SimpleNamespace(setText=lambda _text: None))

        def present(self, _title, visible):
            events.append(("visible", visible))

    class Navigation:
        def __init__(self, _ex):
            pass

        def prepare(self, _surface):
            events.append("page-ready")
            yield None

        def present(self, _surface):
            events.append("target-action")
            yield None
            return [{"target": "real-control", "action": "point"}]

    def introduction(_ex, *_args, **_kwargs):
        yield None

    def voice_start(_ex, spoken):
        events.append(("audio-start", spoken))

    def voice_finish(_ex, **_kwargs):
        if any(isinstance(event, tuple) and event[0] == "audio-start" for event in events):
            events.append("audio-wait")
            yield None

    monkeypatch.setattr(playback, "TourRecording", Recording)
    monkeypatch.setattr(playback, "DemoPresentation", Presentation)
    monkeypatch.setattr(playback, "show_introduction", introduction)
    monkeypatch.setattr(narration, "start_speaking", voice_start)
    monkeypatch.setattr(narration, "finish_speaking", voice_finish)
    item = scene("voice", "Title", "Visible explanation", speech_text="Spoken explanation")
    ex = SimpleNamespace(
        selector=SimpleNamespace(canvas_authoring_status=None),
        cancel_requested=False,
        scenario_id="demo.setup-models-accounts", output=tmp_path,
        parameters={"record_video": False, "video_fps": "24", "show_hints": False,
                    "narration_enabled": True, "speed_percent": 100, "screenshots": False},
        final_evidence={}, defer=lambda *_args: None,
        settle=lambda _seconds: None,
        progress=SimpleNamespace(emit=lambda *_args: None),
    )

    list(playback.present_scenes(ex, (item,), Navigation, "Setup"))

    assert events.index("page-ready") < events.index(("audio-start", "Spoken explanation"))
    assert events.index(("audio-start", "Spoken explanation")) < events.index("target-action")
    assert events.index("target-action") < events.index("audio-wait")
    assert ("visible", "Visible explanation") in events
    assert ex.final_evidence["overview_scenes"][0]["actions"] == [
        {"target": "real-control", "action": "point"}
    ]


def test_setup_prepare_waits_for_its_actual_window_before_scene_ready(qtbot):
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget
    from application_test_lab.setup_tour.navigation import SetupNavigation

    previous, settings = QWidget(), QWidget()
    qtbot.addWidget(previous)
    qtbot.addWidget(settings)
    previous.show()
    settings.show()
    control = QPushButton("Readiness", settings)
    control.setGeometry(20, 20, 140, 36)
    control.show()
    previous.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is previous)

    settled = False
    execution = SimpleNamespace(
        host=settings,
        presentation=SimpleNamespace(timing=SimpleNamespace(feedback=0.05)),
        wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate),
        settle=lambda _seconds: SimpleNamespace(predicate=lambda: settled),
    )
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation._prepared_targets = []
    navigation._preparing = False

    def show(_surface):
        navigation._prepared_targets.append(control)
        yield None

    navigation.show = show
    preparation = navigation.prepare("readiness")
    assert next(preparation) is None
    activation = next(preparation)
    assert not activation.predicate()  # The preceding Canvas/window is still active.
    settings.activateWindow()
    qtbot.waitUntil(activation.predicate)
    layout = next(preparation)
    assert not layout.predicate()
    settled = True
    assert layout.predicate()
    with pytest.raises(StopIteration):
        next(preparation)


def test_voice_destination_points_to_disabled_agent_button_without_activating_it(qtbot):
    from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.setup_tour.navigation import SetupNavigation

    host = QWidget()
    host.resize(560, 360)
    layout = QVBoxLayout(host)
    description = QLabel("Voice destinations", host)
    description.setObjectName("voiceDescription")
    annotate = QPushButton("Annotate", host)
    annotate.setObjectName("voice_annotate_btn")
    agent = QPushButton("Agent task", host)
    agent.setObjectName("agent_voice_task_btn")
    agent.setEnabled(False)
    for widget in (description, annotate, agent):
        layout.addWidget(widget)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitUntil(lambda: all(widget.isVisible() for widget in (description, annotate, agent)))

    class Execution:
        parameters = {"reduced_motion": True}
        selector = None

        def settle(self, _seconds):
            return None

        def defer(self, *_args):
            pass

        def cancel(self):
            pass

    execution = Execution()
    execution.presentation = DemoPresentation(execution, host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation.selector = SimpleNamespace(tools_panel=SimpleNamespace(
        voice_annotate_btn=annotate, agent_voice_task_btn=agent))
    navigation._prepared_surface = "voice_provider"
    navigation._prepared_targets = [annotate, agent]
    clicked = []
    annotate.clicked.connect(lambda: clicked.append("annotate"))
    agent.clicked.connect(lambda: clicked.append("agent"))
    try:
        flow = navigation.present("voice_provider")
        while True:
            try:
                next(flow)
            except StopIteration as completed:
                evidence = completed.value
                break
        assert evidence == [
            {"target": "voice_annotate_btn", "action": "point", "enabled": True},
            {"target": "agent_voice_task_btn", "action": "point", "enabled": False},
        ]
        assert agent.geometry().contains(execution.presentation.cursor.position.toPoint())
        with pytest.raises(RuntimeError, match="отключён|disabled"):
            list(execution.presentation.click(agent))
        assert not agent.isEnabled() and clicked == []
    finally:
        execution.presentation.close()


def test_voice_destination_prepares_canvas_before_narration(qtbot):
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget
    from application_test_lab.setup_tour.navigation import SetupNavigation

    settings, canvas = QWidget(), QWidget()
    qtbot.addWidget(settings)
    qtbot.addWidget(canvas)
    canvas.resize(800, 500)
    annotate = QPushButton("Annotate", canvas)
    annotate.setObjectName("voice_annotate_btn")
    annotate.move(20, 20)
    agent = QPushButton("Agent task", canvas)
    agent.setObjectName("agent_voice_task_btn")
    agent.move(20, 70)
    agent.setEnabled(False)
    canvas.tools_panel = SimpleNamespace(
        voice_annotate_btn=annotate, agent_voice_task_btn=agent)
    settings.show()
    canvas.show()
    settings.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is settings)

    execution = SimpleNamespace(host=settings, presentation=SimpleNamespace(
        timing=SimpleNamespace(feedback=0.05)),
        wait=lambda predicate, *_args: predicate,
        settle=lambda _seconds: None)
    execution.set_host = lambda host: setattr(execution, "host", host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation.selector = canvas
    navigation.main_window = settings
    navigation._prepared_targets = []
    navigation._preparing = False
    clicked = []
    annotate.clicked.connect(lambda: clicked.append("annotate"))
    agent.clicked.connect(lambda: clicked.append("agent"))

    for waiting in navigation.prepare("voice_provider"):
        if callable(waiting):
            qtbot.waitUntil(waiting)
    assert execution.host is canvas
    assert QApplication.activeWindow() is canvas
    assert navigation._prepared_targets == [annotate, agent]
    assert not agent.isEnabled() and clicked == []


@pytest.mark.parametrize('surface, attr, control', [
    ('sam', 'models_tab', 'sam_storage_group'),
    ('omniparser', 'omniparser_tab', 'models_group'),
])
@pytest.mark.parametrize('explicitly_hidden', [False, True])
def test_setup_waits_for_actual_lazy_model_subpage_without_forcing_hidden_controls(
    monkeypatch, qtbot, surface, attr, control, explicitly_hidden,
):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QGroupBox, QTabWidget, QVBoxLayout, QWidget
    import gui.cv_settings_tab as settings
    from application_test_lab.setup_tour.navigation import SetupNavigation

    class Models(QWidget):
        def __init__(self, _manager, parent=None):
            super().__init__(parent)
            group = QGroupBox('Actual model storage', self)
            group.setObjectName(control)
            setattr(self, control, group)
            QVBoxLayout(self).addWidget(group)
            if explicitly_hidden:
                group.hide()

    class Page(QWidget):
        settings_subpage_created = Signal(str)
        select_settings_subpage = settings.CVSettingsTab.select_settings_subpage
        ensure_settings_subpage = settings.CVSettingsTab.ensure_settings_subpage
        _on_settings_subpage_selected = settings.CVSettingsTab._on_settings_subpage_selected

        def __init__(self):
            super().__init__()
            self.settings_manager = object()
            self.main_tabs = QTabWidget(self)
            QVBoxLayout(self).addWidget(self.main_tabs)
            self.main_tabs.addTab(QWidget(), 'Settings')
            container = QWidget(self.main_tabs)
            QVBoxLayout(container)
            self._subpage_containers = {attr: container}
            setattr(self, attr, None)
            self.main_tabs.addTab(container, 'Models')
            self.main_tabs.currentChanged.connect(self._on_settings_subpage_selected)

    monkeypatch.setattr(settings, '_load_cv_subtab_class', lambda *_args: Models)
    page = Page()
    qtbot.addWidget(page)
    page.show()
    qtbot.waitUntil(page.isVisible)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = SimpleNamespace(wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate))
    navigation._page = lambda requested: page if requested == 'cv_settings_tab' else None
    navigation._preparing = True
    navigation._prepared_surface = surface
    navigation._prepared_targets = []
    navigation._scroll_state = {}
    presentation = navigation.show(surface)
    readiness = next(presentation)
    child = getattr(page, attr)
    target = getattr(child, control)
    assert not readiness.predicate()  # addWidget has queued the first show.
    assert navigation._prepared_targets == []
    if explicitly_hidden:
        qtbot.waitUntil(child.isVisible)
        assert not readiness.predicate()
        assert target.isHidden()
        presentation.close()
    else:
        qtbot.waitUntil(readiness.predicate)
        list(presentation)
        assert navigation._prepared_targets == [target]
        assert target.isVisible()


@pytest.mark.parametrize('surface', [
    'model_account', 'model_roles', 'agent_model', 'code_model',
    'voice', 'yolo_tasks', 'cv_model',
])
@pytest.mark.parametrize('editable', [False, True])
def test_setup_preview_reopens_real_choices_without_changing_model(qtbot, surface, editable):
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.setup_tour.navigation import SetupNavigation

    host = QWidget()
    host.resize(560, 360)
    combo = QComboBox(host)
    combo.setObjectName('llmTaskModel_agent')
    combo.setEditable(editable)
    combo.addItem('Not configured', {'profile_id': '', 'model_id': ''})
    for index in range(8):
        combo.addItem(f'Model {index}', {'profile_id': 'existing', 'model_id': str(index)})
    combo.setCurrentIndex(4)
    set_combo_item_enabled(combo, 8, False)
    QVBoxLayout(host).addWidget(combo)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitUntil(combo.isVisible)
    opened, changes = [], []
    combo.currentIndexChanged.connect(changes.append)
    combo.activated.connect(lambda _index: changes.append('activated'))
    execution = SimpleNamespace(
        parameters={'reduced_motion': True}, selector=None,
        defer=lambda *_args: None, cancel=lambda: None,
        settle=lambda _seconds: opened.append(combo.view().isVisible()),
    )
    execution.presentation = DemoPresentation(execution, host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation._popup_combo = None
    navigation._prepared_surface = surface
    navigation._prepared_targets = [combo]
    selected = combo.currentData().copy()
    try:
        for _repeat in range(2):
            flow = navigation.present(surface)
            while True:
                try:
                    next(flow)
                except StopIteration as completed:
                    evidence = completed.value
                    break
                qtbot.wait(1)
            assert evidence[-1] == {
                'target': 'llmTaskModel_agent', 'action': 'options_previewed', 'options': 9}
            assert evidence[0]['selectable_options'] == 8
            assert not combo.view().isVisible()
            assert navigation._popup_combo is None
            assert combo.currentIndex() == 4 and combo.currentData() == selected
            assert not combo_item_enabled(combo, 8)
        assert any(opened)
        assert not changes  # No settings callback or choice activation.
    finally:
        execution.presentation.close()


def test_setup_preview_reports_real_opening_failure_and_cleans_up(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.setup_tour.navigation import SetupNavigation

    class UnavailablePopup(QComboBox):
        def keyPressEvent(self, event):
            if event.key() == Qt.Key.Key_Down and event.modifiers() & Qt.KeyboardModifier.AltModifier:
                event.accept()
            else:
                super().keyPressEvent(event)

    host = QWidget()
    host.resize(560, 360)
    combo = UnavailablePopup(host)
    combo.setObjectName('llmTaskModel_agent')
    combo.addItems(['Not configured', 'Saved model'])
    combo.setCurrentIndex(1)
    QVBoxLayout(host).addWidget(combo)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitUntil(combo.isVisible)
    execution = SimpleNamespace(
        parameters={'reduced_motion': True}, selector=None,
        defer=lambda *_args: None, cancel=lambda: None, settle=lambda _seconds: None,
    )
    execution.presentation = DemoPresentation(execution, host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation._popup_combo = None
    try:
        flow = navigation._show_combo_options(combo)
        with pytest.raises(RuntimeError, match='Setup choices did not open: llmTaskModel_agent; enabled=True, options=2'):
            for _waiting in flow:
                qtbot.wait(1)
        assert combo.currentIndex() == 1
        assert not combo.view().isVisible()
        assert navigation._popup_combo is None
    finally:
        execution.presentation.close()


def test_setup_previews_connections_in_borrowed_window_without_changing_settings(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.live_session import BorrowedWindows
    from application_test_lab.setup_tour.navigation import SetupNavigation

    host = QWidget()
    host.resize(560, 360)
    combo = QComboBox(host)
    combo.setObjectName("codexConnectionSource")
    combo.addItem("ChatGPT", "chatgpt")
    combo.addItem("OpenCodex", "opencodex")
    QVBoxLayout(host).addWidget(combo)
    qtbot.addWidget(host)
    host.show()
    host.activateWindow()
    qtbot.waitUntil(combo.isVisible)
    execution = SimpleNamespace(
        parameters={"reduced_motion": True}, selector=None,
        defer=lambda *_args: None, cancel=lambda: None, settle=lambda seconds: seconds,
    )
    execution.presentation = DemoPresentation(execution, host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation._popup_combo = None
    changes, observed, cancelled = [], [], []
    guard = BorrowedWindows((host,), lambda: cancelled.append(True))
    combo.activated.connect(changes.append)
    try:
        for delay in navigation._show_combo_options(combo):
            if combo.view().isVisible() and not observed:
                observed.append(True)
                # Input outside the synchronous scripted gesture stays blocked,
                # including inside the native popup during the narration hold.
                qtbot.keyClick(combo.view(), Qt.Key.Key_Down)
                qtbot.keyClick(combo.view(), Qt.Key.Key_Return)
                assert combo.view().isVisible()
            qtbot.wait(round((delay or 0) * 1000))
        assert any(observed)
        assert combo.currentData() == "chatgpt" and not changes and not cancelled
        assert not combo.view().isVisible() and navigation._popup_combo is None
    finally:
        execution.presentation.close()
        guard.close()


@pytest.mark.parametrize('configured', [False, True])
def test_setup_preview_keeps_unconfigured_or_empty_model_list(qtbot, configured):
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.setup_tour.navigation import SetupNavigation

    host = QWidget()
    host.resize(560, 360)
    combo = QComboBox(host)
    combo.setObjectName('llmTaskModel_agent')
    if configured:
        combo.addItem('Not configured', {'profile_id': '', 'model_id': ''})
    QVBoxLayout(host).addWidget(combo)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitUntil(combo.isVisible)
    execution = SimpleNamespace(
        parameters={'reduced_motion': True}, selector=None,
        defer=lambda *_args: None, cancel=lambda: None, settle=lambda _seconds: None,
    )
    execution.presentation = DemoPresentation(execution, host)
    navigation = object.__new__(SetupNavigation)
    navigation.ex = execution
    navigation._popup_combo = None
    navigation._prepared_surface = 'agent_model'
    navigation._prepared_targets = [combo]
    changes = []
    combo.currentIndexChanged.connect(changes.append)
    try:
        flow = navigation.present('agent_model')
        while True:
            try:
                next(flow)
            except StopIteration as completed:
                evidence = completed.value
                break
            qtbot.wait(1)
        assert evidence[0]['options'] == int(configured)
        assert combo.count() == int(configured)
        assert combo.currentData() == ({'profile_id': '', 'model_id': ''} if configured else None)
        assert len(evidence) == (2 if configured else 1)
        assert not changes and not combo.view().isVisible()
    finally:
        execution.presentation.close()
