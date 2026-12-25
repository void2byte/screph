from ui_common import notifications

from contextlib import contextmanager
from types import SimpleNamespace
import queue
import threading

import pytest

from voice_control.session import AudioFormat, AudioFrame, VoiceSessionMode, VoiceSessionRequest
from voice_control.session.ports import ProviderCallbacks
from voice_control.screph_integration.chatgpt_voice import (
    ChatGPTVoiceSession,
    _has_voiced_pcm,
)


@pytest.fixture
def voice_settings_runtime(qtbot):
    """The account card owns an asynchronous native-runtime discovery job."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    previous = set(getattr(app, "_screph_codex_runtime_controllers", {}))
    yield
    controllers = getattr(app, "_screph_codex_runtime_controllers", {})
    owned = [controllers[key] for key in set(controllers) - previous]
    for controller in owned:
        controller.jobs.shutdown()
    # pytest does not execute QApplication.exec()/aboutToQuit. Drain the jobs
    # before interpreter teardown instead of leaving a live QThread behind.
    qtbot.waitUntil(lambda: all(not item.jobs.is_running for item in owned), timeout=7000)
    for key in set(controllers) - previous:
        controllers.pop(key).deleteLater()


class FakePeer:
    def __init__(self, offer=True):
        self.events = queue.Queue()
        self.offer = offer
        self.closed = False
        self.audio = []

    def open(self):
        if self.offer:
            self.events.put({'type': 'offer', 'sdp': 'fixture-offer'})

    def answer(self, sdp):
        assert sdp == 'fixture-answer'
        self.events.put({'type': 'ready'})

    def push(self, payload):
        self.audio.append(payload)

    def finish(self):
        self.events.put({'type': 'drained'})

    def close(self):
        self.closed = True

    def wait_closed(self, timeout):
        return self.closed


class FakeClient:
    def __init__(self, fail=False):
        self.notifications = queue.Queue()
        self.calls = []
        self.running = True
        self.fail = fail

    def close(self):
        self.running = False
        return True

    @contextmanager
    def events(self):
        yield self.notifications

    def request(self, method, params=None, **kwargs):
        self.calls.append((method, params))
        if method == 'account/read':
            return {'account': {'type': 'chatgpt'}}
        if method == 'thread/start':
            return {'thread': {'id': 'voice-thread'}}
        if method == 'thread/realtime/start':
            assert params['version'] == 'v3' and params['transport']['type'] == 'webrtc'
            assert params['outputModality'] == 'audio'
            if self.fail:
                self.send('thread/realtime/error', message='secret upstream detail')
            else:
                self.send('thread/realtime/sdp', sdp='fixture-answer')
        return {}

    def send(self, method, **params):
        self.notifications.put((method, {'threadId': 'voice-thread', **params}))


def make_session(*, fail=False, offer=True):
    request = VoiceSessionRequest(consumer_request_id='voice-test', provider_id='chatgpt',
                                  mode=VoiceSessionMode.LIVE, audio_format=AudioFormat(sample_rate_hz=24000))
    client = FakeClient(fail)
    account = SimpleNamespace(client=lambda **kwargs: client, close=lambda: setattr(client, 'running', False))
    peer = FakePeer(offer)
    session = ChatGPTVoiceSession(request, account, peer, connect_voice=lambda *a, **kw: client)
    partials, finals, errors = [], [], []
    callbacks = ProviderCallbacks(partials.append, lambda text: None, finals.append, errors.append)
    return session, client, peer, callbacks, partials, finals, errors


def test_voice_consumes_only_current_user_transcripts_and_closes(qtbot):
    session, client, peer, callbacks, partials, finals, errors = make_session()
    session.start(callbacks)
    try:
        client.send('thread/realtime/transcript/delta', role='assistant', delta='Not an annotation')
        client.notifications.put(('thread/realtime/transcript/done', {'threadId': 'other', 'role': 'user', 'text': 'Unrelated'}))
        client.send('thread/realtime/transcript/delta', role='user', delta='Blue ')
        client.send('thread/realtime/transcript/delta', role='user', delta='circle')
        client.send('thread/realtime/transcript/done', role='user', text='Blue circle.')
        qtbot.waitUntil(lambda: finals == ['Blue circle.'])
        assert partials == ['Blue ', 'Blue circle']
        session.submit_audio(AudioFrame('test', 0, 0, b'\x01\x00', AudioFormat(sample_rate_hz=24000)))
        assert peer.audio == [b'\x01\x00']
        assert session.finish_input(captured_audio=None, audio_format=AudioFormat(sample_rate_hz=24000)).text == 'Blue circle.'
        assert not errors
    finally:
        session.close()
        session.close()
    assert peer.closed and not client.running
    assert session._monitor is not None and not session._monitor.is_alive()
    assert [method for method, _ in client.calls].count('thread/realtime/stop') == 1
    session._transcript('thread/realtime/transcript/done', {'role': 'user', 'text': 'Late callback'})
    assert finals == ['Blue circle.']


def test_finish_waits_for_speech_after_an_earlier_final(qtbot):
    session, client, _peer, callbacks, _partials, finals, _errors = make_session()
    session.start(callbacks)
    result = []
    try:
        client.send('thread/realtime/transcript/done', role='user', text='First phrase.')
        qtbot.waitUntil(lambda: finals == ['First phrase.'])
        session.submit_audio(AudioFrame(
            'test', 0, 0, b'\xd0\x07' * 480,
            AudioFormat(sample_rate_hz=24000),
        ))
        worker = threading.Thread(target=lambda: result.append(
            session.finish_input(
                captured_audio=None,
                audio_format=AudioFormat(sample_rate_hz=24000),
            ).text
        ))
        worker.start()
        worker.join(2.4)
        assert worker.is_alive(), 'Earlier final must not complete later speech'
        client.send('thread/realtime/transcript/done', role='user', text='Second phrase.')
        worker.join(4)
        assert not worker.is_alive()
        assert result == ['First phrase. Second phrase.']
    finally:
        session.close()


def test_chatgpt_tail_voice_activity_ignores_isolated_mic_spike():
    assert not _has_voiced_pcm(b'\xd0\x07' + b'\x00\x00' * 479)
    assert _has_voiced_pcm(b'\xd0\x07' * 480)


def test_voice_provider_error_is_bounded_and_does_not_leak_details():
    session, client, peer, callbacks, *_ = make_session(fail=True)
    try:
        with pytest.raises(RuntimeError, match='unavailable') as error:
            session.start(callbacks)
        assert 'secret' not in str(error.value)
    finally:
        session.close()
    assert peer.closed and not client.running


def test_voice_media_queue_overflow_explains_delivery_delay():
    session, client, peer, callbacks, *_ = make_session(offer=False)
    peer.events.put({'type': 'error', 'reason': 'queue_overflow'})
    try:
        with pytest.raises(RuntimeError, match='delivery fell behind'):
            session.start(callbacks)
    finally:
        session.close()
    assert peer.closed and not client.running


def test_cancel_interrupts_pending_start_without_gui_delivery():
    session, client, peer, callbacks, *_ = make_session(offer=False)
    finished = threading.Event()

    def start():
        try:
            session.start(callbacks)
        except RuntimeError:
            pass
        finally:
            session.close()
            finished.set()

    worker = threading.Thread(target=start)
    worker.start()
    session.request_cancel()
    assert finished.wait(3)
    worker.join()
    assert peer.closed and not client.running


def test_chatgpt_settings_roundtrip_and_live_selection(qtbot, monkeypatch, voice_settings_runtime):
    from test_voice_synthetic_recognition import MemoryVoiceSettings
    from voice_control.settings_defaults import get_voice_control_default_settings
    from voice_control.runtime_settings import VoiceRecognizerRuntimeState
    from voice_control.ui.settings_tab import SettingsTabRecognizer
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard

    monkeypatch.setattr(ChatGPTConnectionCard, 'showEvent', lambda *args: None)
    data = get_voice_control_default_settings()
    backend = MemoryVoiceSettings(data)
    widget = SettingsTabRecognizer(backend)
    qtbot.addWidget(widget)
    widget.recognizer_type_combo.setCurrentIndex(widget.recognizer_type_combo.findData('chatgpt'))
    page = widget.settings_widgets['chatgpt']
    page.duration.setValue(120)
    assert widget.apply_settings()
    assert backend.get_setting('voice_recognition.chatgpt.max_duration') == 120
    state = VoiceRecognizerRuntimeState.load(backend)
    assert state.recognizer_type == 'chatgpt' and state.is_streaming_selected()

    widget.show()
    draft = page.get_settings()
    assert page._card.info_button.isHidden()
    assert page.dictation_info.objectName() == 'chatgptVoiceDictationInfo'
    assert page.model_info_button.objectName() == 'chatgptVoiceModelHelp'
    assert 'экспериментально' in page.dictation_label.text()
    assert page.model_info.text() == 'Модель распознавания: ChatGPT / Codex'
    for button, explanation in (
        (page.dictation_info, 'Аудио отправляется OpenAI'),
        (page.model_info_button, 'Выбор текстовой модели LLM не меняет распознавание'),
    ):
        assert button.accessibleName()
        button.click()
        assert button.popup.isVisible()
        assert explanation in button.popup.browser.toPlainText()
        assert page.duration.isVisibleTo(page)
        assert page._card.isVisibleTo(page)
        with monkeypatch.context() as translated:
            translated.setattr(page, 'tr', lambda text: 'translated: ' + text)
            page.retranslate_ui()
            assert button.popup.isVisible()
            assert button.popup.browser.toPlainText().startswith('translated: ')
        button.popup.hide()
        page.retranslate_ui()
        assert page.get_settings() == draft
        assert widget.recognizer_type_combo.currentData() == 'chatgpt'
        assert backend.get_setting('voice_recognition.chatgpt.max_duration') == 120


def test_chatgpt_gui_preserves_edits_on_switch_close_and_reopen(qtbot, monkeypatch, voice_settings_runtime):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from test_voice_synthetic_recognition import MemoryVoiceSettings
    from voice_control.settings_defaults import get_voice_control_default_settings
    from voice_control.ui.settings_tab import SettingsTabRecognizer
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard

    monkeypatch.setattr(ChatGPTConnectionCard, 'showEvent', lambda *args: None)
    notices = []
    monkeypatch.setattr(notifications, 'information', lambda *args: notices.append(args))
    backend = MemoryVoiceSettings(get_voice_control_default_settings())
    backend.set_setting('voice_recognition.recognizer_type', 'chatgpt')
    backend.set_setting('voice_recognition.chatgpt.max_duration', 120)
    widget = SettingsTabRecognizer(backend)
    qtbot.addWidget(widget)
    widget.show()
    assert not notices
    assert widget.recognizer_type_combo.currentData() == 'chatgpt'
    duration = widget.settings_widgets['chatgpt'].duration
    assert duration.value() == 120
    duration.setFocus()
    qtbot.keyClick(duration, Qt.Key.Key_Up)
    # Leave before the debounce timer can commit the last edit.
    widget.recognizer_type_combo.setFocus()
    qtbot.keyClick(widget.recognizer_type_combo, Qt.Key.Key_Home)
    assert widget.recognizer_type_combo.currentData() == 'vosk'
    assert backend.get_setting('voice_recognition.chatgpt.max_duration') == 121
    # The Vosk page is still a draft: its configured model is absent.
    assert backend.get_setting('voice_recognition.recognizer_type') == 'chatgpt'
    qtbot.keyClick(widget.recognizer_type_combo, Qt.Key.Key_End)
    assert widget.recognizer_type_combo.currentData() == 'chatgpt'
    duration.setFocus()
    qtbot.keyClick(duration, Qt.Key.Key_Up)
    widget.close()
    assert backend.get_setting('voice_recognition.chatgpt.max_duration') == 122
    reopened = SettingsTabRecognizer(backend)
    qtbot.addWidget(reopened)
    assert reopened.recognizer_type_combo.currentData() == 'chatgpt'
    assert reopened.settings_widgets['chatgpt'].duration.value() == 122
    assert not notices
