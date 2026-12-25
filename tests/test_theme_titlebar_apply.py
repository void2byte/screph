import gui.theme as theme
from PySide6.QtCore import Qt


class _FakeWidget:
    def __init__(
        self,
        *,
        is_window=True,
        flags=Qt.WindowType.Window,
        translucent=False,
        title="Screph",
    ):
        self._is_window = is_window
        self._flags = flags
        self._translucent = translucent
        self._title = title
        self._properties = {}

    def isWindow(self):
        return self._is_window

    def windowFlags(self):
        return self._flags

    def windowTitle(self):
        return self._title

    def testAttribute(self, attr):
        if attr == Qt.WidgetAttribute.WA_TranslucentBackground:
            return self._translucent
        return False

    def property(self, name):
        return self._properties.get(name)

    def setProperty(self, name, value):
        self._properties[name] = value


def test_titlebar_scheme_target_accepts_regular_window():
    widget = _FakeWidget()

    assert theme._is_titlebar_scheme_target(widget) is True


def test_titlebar_scheme_target_skips_frameless_tooltip_window():
    widget = _FakeWidget(
        flags=Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
    )

    assert theme._is_titlebar_scheme_target(widget) is False


def test_titlebar_scheme_target_skips_translucent_window():
    widget = _FakeWidget(translucent=True)

    assert theme._is_titlebar_scheme_target(widget) is False


def test_schedule_titlebar_scheme_apply_runs_once_and_clears_pending(monkeypatch):
    widget = _FakeWidget()
    scheduled = []
    applied = []

    monkeypatch.setattr(theme.shiboken6, "isValid", lambda obj: True)
    monkeypatch.setattr(
        theme.QTimer,
        "singleShot",
        lambda delay_ms, callback: scheduled.append((delay_ms, callback)),
    )
    monkeypatch.setattr(
        theme,
        "apply_titlebar_scheme_for_widget",
        lambda current_widget: applied.append(current_widget),
    )

    theme._schedule_titlebar_scheme_apply(widget)
    theme._schedule_titlebar_scheme_apply(widget)

    assert len(scheduled) == 1
    assert scheduled[0][0] == 0
    assert widget.property(theme._TITLEBAR_APPLY_PENDING) is True

    scheduled[0][1]()

    assert applied == [widget]
    assert widget.property(theme._TITLEBAR_APPLY_PENDING) is False


def test_schedule_titlebar_scheme_apply_skips_ineligible_window(monkeypatch):
    widget = _FakeWidget(flags=Qt.WindowType.Tool)
    scheduled = []

    monkeypatch.setattr(
        theme.QTimer,
        "singleShot",
        lambda delay_ms, callback: scheduled.append((delay_ms, callback)),
    )

    theme._schedule_titlebar_scheme_apply(widget)

    assert scheduled == []


class _FakeApp:
    def __init__(self, widgets):
        self._widgets = list(widgets)
        self.installed_filters = []

    def installEventFilter(self, event_filter):
        self.installed_filters.append(event_filter)

    def topLevelWidgets(self):
        return list(self._widgets)


def test_install_titlebar_auto_apply_skips_live_filter_on_windows(monkeypatch):
    widgets = [_FakeWidget(), _FakeWidget(flags=Qt.WindowType.Tool)]
    app = _FakeApp(widgets)
    scheduled = []

    monkeypatch.setattr(theme.os, "name", "nt", raising=False)
    monkeypatch.setattr(
        theme,
        "_schedule_titlebar_scheme_apply",
        lambda widget: scheduled.append(widget),
    )

    theme.install_titlebar_auto_apply(app)

    assert app.installed_filters == []
    assert scheduled == [widgets[0]]


def test_install_titlebar_auto_apply_installs_filter_when_enabled(monkeypatch):
    widgets = [_FakeWidget()]
    app = _FakeApp(widgets)
    scheduled = []
    fake_filter = object()

    monkeypatch.setattr(theme.os, "name", "posix", raising=False)
    monkeypatch.setattr(
        theme,
        "_schedule_titlebar_scheme_apply",
        lambda widget: scheduled.append(widget),
    )
    monkeypatch.setattr(
        theme,
        "_TitlebarAutoApplier",
        lambda parent: fake_filter,
    )

    theme.install_titlebar_auto_apply(app)

    assert app.installed_filters == [fake_filter]
    assert scheduled == widgets
