"""Settings-tour contracts; these component tests do not log in or use a provider."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGroupBox, QLabel, QLineEdit, QPushButton,
    QToolButton, QVBoxLayout, QWidget,
)

from application_test_lab.setup_tour.navigation import SetupNavigation
from application_test_lab.journeys.base import PrerequisiteUnavailable


@pytest.fixture
def connection_page(qtbot):
    page = QWidget()
    qtbot.addWidget(page)
    layout = QVBoxLayout(page)
    def add(parent, name, cls=QLineEdit):
        widget = cls(parent)
        widget.setObjectName(name)
        parent.layout().addWidget(widget)
        return widget
    card = QWidget(page)
    layout.addWidget(card)
    QVBoxLayout(card)
    page.chatgpt_card = card
    card.source = add(card, "codexConnectionSource", QComboBox)
    card.source.addItem("ChatGPT", "chatgpt")
    card.source.addItem("OpenCodex", "opencodex")
    card.source.setCurrentIndex(1)  # The tour must not switch a user's route.
    card.account = QWidget(card)
    card.layout().addWidget(card.account)
    QVBoxLayout(card.account)
    card.account.status_label = add(card.account, "chatgptStatus", QLabel)
    card.account.limits_label = add(card.account, "chatgptLimits", QLabel)
    card.account.limits_label.setText("Remaining usage")
    card.account.login_button = add(card.account, "chatgptLogin", QPushButton)
    card.account.device_button = add(card.account, "chatgptDeviceLogin", QPushButton)
    card.account.refresh_button = add(card.account, "chatgptRefresh", QPushButton)
    card.account.hide()
    card.desktop_ui = add(card, "codexUseDesktopUi", QCheckBox)
    card.desktop_ui.setChecked(True)
    runtime = QWidget(card)
    card.layout().addWidget(runtime)
    QVBoxLayout(runtime)
    card.runtime_card = runtime
    runtime.controller = SimpleNamespace(jobs=SimpleNamespace(is_running=False))
    runtime.search_button = add(runtime, "codexFindInstallation", QPushButton)
    runtime.advanced_toggle = add(runtime, "codexAdvancedToggle", QToolButton)
    runtime.advanced_toggle.setCheckable(True)
    runtime.advanced = QWidget(runtime)
    runtime.layout().addWidget(runtime.advanced)
    QVBoxLayout(runtime.advanced)
    runtime.browse_button = add(runtime.advanced, "codexBrowse", QPushButton)
    runtime.install_button = add(runtime.advanced, "codexInstallManaged", QPushButton)
    runtime.advanced_toggle.toggled.connect(runtime.advanced.setVisible)
    runtime.advanced.hide()
    page._connection_rows = {}
    for key in ("openai", "custom_openai_compat", "openrouter", "ollama"):
        page._connection_rows[key] = SimpleNamespace(
            api_key_edit=add(page, key + "Key"),
            endpoint_edit=add(page, key + "Endpoint"),
            name_label=add(page, key + "Name", QLabel),
        )
    page.advanced_group = QGroupBox(page)
    layout.addWidget(page.advanced_group)
    page.advanced_group.setCheckable(True)
    QVBoxLayout(page.advanced_group)
    page.advanced_content = QWidget(page.advanced_group)
    page.advanced_group.layout().addWidget(page.advanced_content)
    QVBoxLayout(page.advanced_content)
    page.profile_model_edit = add(page.advanced_content, "profileModel")
    page.profile_api_key_edit = add(page.advanced_content, "profileKey")
    page.check_profile_btn = add(page.advanced_content, "profileCheck", QPushButton)
    page.advanced_group.toggled.connect(page.advanced_content.setVisible)
    page.advanced_group.setChecked(False)
    page._access_jobs = SimpleNamespace(is_running=False)
    page.task_models_group = QGroupBox(page)
    layout.addWidget(page.task_models_group)
    QVBoxLayout(page.task_models_group)
    page.agent_task_model_combo = add(page.task_models_group, "agentTaskModel", QComboBox)
    page.cv_task_model_combo = add(page.task_models_group, "cvTaskModel", QComboBox)
    page.codegen_task_model_combo = add(page.task_models_group, "codegenTaskModel", QComboBox)
    page.show()
    return page


def navigation_for(page, monkeypatch):
    navigation = object.__new__(SetupNavigation)
    navigation._expansion_state = {}
    navigation._echo_modes = {}
    navigation._popup_combo = None
    navigation.ex = SimpleNamespace(final_evidence={}, host=page,
                                    wait=lambda predicate, *_: predicate)
    points = []
    def point(widget):
        assert widget.isVisible() and widget.isEnabled()
        points.append(widget)
        yield None
    monkeypatch.setattr(navigation, "_page", lambda _attr: page)
    monkeypatch.setattr(navigation, "_point", point)
    return navigation, points

@pytest.mark.parametrize("surface,expected", [
    ("api_keys", "openaiKey"), ("api_endpoint", "custom_openai_compatEndpoint"),
    ("api_profile", "profileModel"), ("api_profile_key", "profileKey"),
    ("api_check", "profileCheck"), ("api_budget", "openrouterName"),
    ("local_models", "ollamaEndpoint"), ("model_account", "codexConnectionSource"),
    ("codex_find", "codexFindInstallation"), ("codex_path", "codexBrowse"),
    ("codex_install", "codexInstallManaged"), ("codex_account", "codexConnectionSource"),
    ("codex_interface", "codexUseDesktopUi"),
])
def test_connection_scene_stays_at_one_control(connection_page, monkeypatch, surface, expected):
    page = connection_page
    navigation, points = navigation_for(page, monkeypatch)
    mutations = []
    for button in page.findChildren(QPushButton):
        button.clicked.connect(lambda: mutations.append("clicked"))
    page.chatgpt_card.source.currentIndexChanged.connect(lambda: mutations.append("route"))
    page.chatgpt_card.desktop_ui.toggled.connect(lambda: mutations.append("interface"))
    for edit in page.findChildren(QLineEdit):
        edit.textChanged.connect(lambda: mutations.append("text"))
    for waiting in navigation.show(surface):
        if callable(waiting):
            assert waiting()
    assert [widget.objectName() for widget in points] == [expected]
    assert not mutations
    assert page.chatgpt_card.source.currentData() == "opencodex"
    assert page.chatgpt_card.desktop_ui.isChecked()
    assert navigation.ex.final_evidence["setup_control_targets"][0]["surface"] == surface

def test_codex_waits_before_expansion_and_restores_it(connection_page, monkeypatch):
    from application_test_lab.program_overview.navigation import OverviewNavigation
    navigation, points = navigation_for(connection_page, monkeypatch)
    runtime = connection_page.chatgpt_card.runtime_card
    runtime.controller.jobs.is_running = True
    journey = navigation.show("codex_path")
    ready = next(journey)
    assert callable(ready) and not ready()
    assert not points and not runtime.advanced_toggle.isChecked()
    # The ordinary discovery completion may collapse this section.
    runtime.advanced_toggle.setChecked(False)
    runtime.controller.jobs.is_running = False
    assert ready()
    list(journey)
    assert points == [runtime.browse_button]
    assert runtime.advanced.isVisible()
    monkeypatch.setattr(OverviewNavigation, "close", lambda _self: None)
    navigation.close()
    assert not runtime.advanced_toggle.isChecked()
    assert not runtime.advanced.isVisible()


def test_model_roles_points_to_each_available_role_instead_of_the_group(connection_page, monkeypatch):
    navigation, points = navigation_for(connection_page, monkeypatch)
    list(navigation.show("model_roles"))
    assert [widget.objectName() for widget in points] == [
        "agentTaskModel", "cvTaskModel", "codegenTaskModel",
    ]


def test_codex_account_shows_existing_route_controls_without_auth_actions(connection_page, monkeypatch):
    card = connection_page.chatgpt_card
    card.source.setCurrentIndex(card.source.findData("chatgpt"))
    card.account.show()
    navigation, points = navigation_for(connection_page, monkeypatch)
    changes = []
    for button in card.account.findChildren(QPushButton):
        button.clicked.connect(lambda: changes.append("action"))
    card.source.currentIndexChanged.connect(lambda: changes.append("route"))

    list(navigation.show("codex_account"))

    assert [widget.objectName() for widget in points] == [
        "codexConnectionSource", "chatgptStatus", "chatgptLogin",
        "chatgptDeviceLogin", "chatgptRefresh", "chatgptLimits",
    ]
    assert card.source.currentData() == "chatgpt"
    assert not changes


def test_disabled_key_does_not_redirect_to_another_group(connection_page, monkeypatch):
    navigation, points = navigation_for(connection_page, monkeypatch)
    connection_page._connection_rows["openai"].api_key_edit.setEnabled(False)
    with pytest.raises(PrerequisiteUnavailable):
        list(navigation.show("api_keys"))
    assert not points


def test_setup_prepares_account_page_then_previews_real_choices_during_speech(
    connection_page, monkeypatch,
):
    from application_test_lab.program_overview.navigation import OverviewNavigation

    navigation, _points = navigation_for(connection_page, monkeypatch)
    source = connection_page.chatgpt_card.source
    selected = source.currentIndex()
    events = []

    def point(_navigation, widget, *, allow_disabled=False):
        assert not allow_disabled
        events.append(("point", widget.objectName()))
        yield None

    class Presentation:
        timing = SimpleNamespace(region_dwell=0.01, feedback=0.01)

        def click(self, widget):
            events.append(("click", widget.objectName()))
            widget.showPopup()
            yield None

        def key(self, widget, key):
            events.append(("key", key))
            QTest.keyClick(widget, key)
            yield None

    monkeypatch.setattr(OverviewNavigation, "_point", point)
    del navigation._point  # Exercise SetupNavigation's prepare/present boundary.
    navigation.ex.presentation = Presentation()
    navigation.ex.settle = lambda _seconds: None
    connection_page.activateWindow()
    QApplication.processEvents()
    navigation._preparing = False
    navigation._prepared_targets = []
    for waiting in navigation.prepare("model_account"):
        if callable(waiting):
            assert waiting()
    assert not events
    assert navigation._prepared_targets == [source]

    presenting = navigation.present("model_account")
    while True:
        try:
            waiting = next(presenting)
        except StopIteration as finished:
            actions = finished.value
            break
        if callable(waiting):
            assert waiting()
    assert events == [
        ("point", "codexConnectionSource"),
        ("click", "codexConnectionSource"),
        ("key", Qt.Key.Key_Escape),
    ]
    assert actions == [
        {"target": "codexConnectionSource", "action": "point"},
        {"target": "codexConnectionSource", "action": "options_previewed", "options": 2},
    ]
    assert source.currentIndex() == selected
    assert not source.view().isVisible()


def test_setup_cancel_closes_owned_combo_popup_without_changing_choice(
    connection_page, monkeypatch,
):
    from application_test_lab.program_overview.navigation import OverviewNavigation

    navigation, _points = navigation_for(connection_page, monkeypatch)
    source = connection_page.chatgpt_card.source
    selected = source.currentIndex()
    source.showPopup()
    assert source.view().isVisible()
    navigation._popup_combo = source
    monkeypatch.setattr(OverviewNavigation, "close", lambda _self: None)

    navigation.close()

    assert not source.view().isVisible()
    assert source.currentIndex() == selected
