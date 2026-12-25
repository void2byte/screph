"""Synthetic ownership evidence; no account, media peer or microphone opens."""

from concurrent.futures import Future
import importlib.util
from pathlib import Path
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest

from test_chatgpt_voice import make_session
from voice_control.session.service import VoiceSessionService
from voice_control.session import VoiceTerminalStatus
from voice_control.screph_integration.chatgpt_voice import ChatGPTVoiceSession


class Immediate:
    def submit(self, fn, *args):
        result = Future()
        try:
            result.set_result(fn(*args))
        except BaseException as exc:
            result.set_exception(exc)
        return result


@pytest.mark.parametrize('timeout', [0, -1, float('nan'), float('inf')])
def test_close_timeout_rejects_unbounded_or_invalid_waits(timeout):
    with pytest.raises(ValueError, match='finite and positive'):
        ChatGPTVoiceSession(None, None, None, close_timeout_seconds=timeout)


def service_for(provider):
    provider.start = lambda callbacks: None
    capture = SimpleNamespace(start=lambda *args: None, cancel=lambda: None, close=lambda: None)
    factory = SimpleNamespace(provider_id='chatgpt', supports_mode=lambda mode: True,
                              create=lambda request: provider, close=lambda: None)
    return VoiceSessionService(capture_factory=SimpleNamespace(
        create=lambda **kwargs: capture, close=lambda: None),
        provider_factories=[factory], executor=Immediate())


@pytest.mark.parametrize('failure', ['pending', 'exception'])
def test_unconfirmed_client_retains_same_service_owner_until_retry(failure):
    provider, client, *_ = make_session()
    provider._client = client
    calls = []
    def close():
        calls.append(client)
        if len(calls) == 1:
            if failure == 'exception':
                raise RuntimeError('synthetic private backend detail')
            return False
        return True
    client.close = close
    service = service_for(provider)
    handle = service.start_session(provider._request)
    handle.cancel()
    assert handle.terminal.status is VoiceTerminalStatus.FAILED
    assert service.active_session_id == service.microphone_owner_session_id == handle.session_id
    assert not provider._closed
    service.close()
    assert calls == [client, client]
    assert service.active_session_id is None and service.microphone_owner_session_id is None
    assert provider._closed
    # Cleanup completion does not rewrite the attempt's terminal result.
    assert handle.terminal.status is VoiceTerminalStatus.FAILED


def test_live_monitor_keeps_event_subscription_and_owner_until_drain():
    provider, client, *_ = make_session()
    provider._client = client
    provider._close_timeout_seconds = .001
    release = threading.Event()
    worker = threading.Thread(target=release.wait)
    worker.start()
    provider._monitor = worker
    exits = []
    context = SimpleNamespace(__exit__=lambda *args: exits.append('exit'))
    provider._events_context = context
    try:
        with pytest.raises(RuntimeError, match='cleanup is pending'):
            provider.close()
        assert not provider._closed and provider._events_context is context
        assert not exits
    finally:
        release.set()
        worker.join(1)
    provider.close()
    provider.close()
    assert provider._closed and exits == ['exit']


def test_peer_pending_keeps_owner_after_other_resources_are_released():
    provider, client, peer, *_ = make_session()
    provider._client = client
    client_closes = []
    client.close = lambda: client_closes.append(client) or True
    disposed = threading.Event()
    peer.wait_closed = lambda timeout: disposed.is_set()
    service = service_for(provider)
    handle = service.start_session(provider._request)
    handle.cancel()
    assert service.active_session_id == handle.session_id and not provider._closed
    disposed.set()
    service.close()
    assert provider._closed and service.active_session_id is None
    assert client_closes == [client]


class Signal:
    def __init__(self):
        self.callbacks = []
    def connect(self, callback):
        self.callbacks.append(callback)
    def emit(self, *args):
        for callback in tuple(self.callbacks):
            callback(*args)


@pytest.fixture
def peer_module(monkeypatch):
    # Execute the real owner with inert native classes, including partial
    # construction failure. Importing this test never initializes WebEngine.
    profiles, pages = [], []
    class Resource:
        def __init__(self, *args):
            self.destroyed = Signal()
            self.deletions = 0
        def deleteLater(self):
            self.deletions += 1
    class Profile(Resource):
        def __init__(self, *args):
            super().__init__(*args)
            profiles.append(self)
    class Page(Resource):
        fail = ''
        def __init__(self, *args):
            if self.fail == 'constructor':
                raise RuntimeError('synthetic page construction failed')
            super().__init__(*args)
            self.loadFinished = Signal()
            pages.append(self)
        def settings(self):
            if self.fail == 'settings':
                raise RuntimeError('synthetic page settings failed')
            return SimpleNamespace(setAttribute=lambda *args: None)
        def setHtml(self, *args):
            if self.fail == 'html':
                raise RuntimeError('synthetic page load failed')
        def runJavaScript(self, *args):
            pass
    class Timer:
        def __init__(self, *args):
            self.timeout = Signal()
        def setInterval(self, value):
            pass
        def start(self):
            pass
        def stop(self):
            pass
    native = ModuleType('PySide6.QtWebEngineCore')
    native.QWebEnginePage, native.QWebEngineProfile = Page, Profile
    native.QWebEngineSettings = SimpleNamespace(WebAttribute=SimpleNamespace(PlaybackRequiresUserGesture=1))
    monkeypatch.setitem(sys.modules, 'PySide6.QtWebEngineCore', native)
    path = Path(__file__).parents[1] / 'voice_control/screph_integration/qt_webrtc_peer.py'
    spec = importlib.util.spec_from_file_location('_synthetic_voice_peer', path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'QTimer', Timer)
    return module, profiles, pages, Page


def test_peer_disposal_requires_page_then_profile_acknowledgements(qapp, peer_module):
    module, profiles, pages, _ = peer_module
    host = module.QtWebRTCHost()
    handle = host.new_peer()
    handle.open()
    handle.close()
    assert not handle.wait_closed(60)  # GUI caller returns immediately.
    assert handle in host._peers and pages[0].deletions == 1
    assert profiles[0].deletions == 0
    handle.close()
    assert pages[0].deletions == 1
    pages[0].destroyed.emit()
    assert handle in host._peers and profiles[0].deletions == 1
    assert not handle.wait_closed(0)
    profiles[0].destroyed.emit()
    assert handle.wait_closed(0) and handle not in host._peers
    host.deleteLater()


@pytest.mark.parametrize('failure', ['constructor', 'settings', 'html'])
def test_partial_open_retains_created_profile_until_destroyed(qapp, peer_module, failure):
    module, profiles, pages, Page = peer_module
    Page.fail = failure
    host = module.QtWebRTCHost()
    handle = host.new_peer()
    handle.open()
    if pages:
        assert pages[0].deletions == 1 and profiles[0].deletions == 0
        pages[0].destroyed.emit()
    assert profiles[0].deletions == 1
    assert handle in host._peers and not handle.wait_closed(0)
    # An answer may already be queued when page destruction is acknowledged.
    host._dispatch(handle, 'answer', 'late-sdp')
    profiles[0].destroyed.emit()
    assert handle.wait_closed(0) and handle not in host._peers
    Page.fail = ''
    handle.open()
    assert len(profiles) == 1 and len(pages) == (failure != 'constructor')
    host.deleteLater()


def test_late_open_after_close_cannot_allocate_native_resources(qapp, peer_module):
    module, profiles, pages, _ = peer_module
    host = module.QtWebRTCHost()
    handle = host.new_peer()
    handle.close()
    handle.open()
    assert not profiles and not pages and handle.wait_closed(0)
    host.deleteLater()
