"""Experimental subscription voice via Codex-owned auth and WebRTC v3.

Only user transcript events are consumed. This is a conversational transport,
not OpenAI's public transcription API; assistant speech is never presented.
"""
from __future__ import annotations

import queue
import math
from array import array
import sys
import threading
import time

from voice_control.session.contracts import AudioFormat, VoiceCapabilityDescriptor, VoiceSessionMode
from voice_control.session.ports import ProviderFinalResult


CHATGPT_VOICE_CAPABILITIES = (
    VoiceCapabilityDescriptor(
        capability_id='voice.chatgpt.live', provider_id='chatgpt',
        mode=VoiceSessionMode.LIVE, transport='cloud', supports_interim=True,
        default_audio_format=AudioFormat(sample_rate_hz=24000),
        sample_rate_configurable=False, requires_credentials=True, maturity='experimental',
    ),
)


def preload_chatgpt_voice_transport():
    """Load Qt's native WebEngine before QApplication, including for late selection."""
    if 'PySide6.QtWebEngineCore' in sys.modules:
        return True
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is not None:
        raise RuntimeError('ChatGPT voice WebEngine must be initialized before QApplication')
    try:
        from PySide6 import QtWebEngineCore  # noqa: F401
    except ImportError:
        return False
    return True


class ChatGPTVoiceProviderFactory:
    provider_id = 'chatgpt'
    capability_descriptors = CHATGPT_VOICE_CAPABILITIES

    def __init__(self, settings_manager):
        self._settings = settings_manager
        self._host = None
        self._closed = False

    def prepare(self):
        if self._closed:
            raise RuntimeError('ChatGPT voice provider is closed')
        if self._host is None:
            if 'PySide6.QtWebEngineCore' not in sys.modules:
                raise RuntimeError('ChatGPT voice transport was not initialized; restart Screph')
            from .qt_webrtc_peer import QtWebRTCHost
            self._host = QtWebRTCHost()

    def supports_mode(self, mode):
        return mode is VoiceSessionMode.LIVE

    def create(self, request):
        if self._closed or self._host is None:
            raise RuntimeError('ChatGPT voice transport is not prepared')
        if request.mode is not VoiceSessionMode.LIVE or request.audio_format != AudioFormat(sample_rate_hz=24000):
            raise ValueError('ChatGPT voice requires live mono PCM16 at 24 kHz')
        from llm.core.chatgpt import get_chatgpt_service

        shared = get_chatgpt_service(self._settings)

        return ChatGPTVoiceSession(request, shared, self._host.new_peer())

    def close(self):
        self._closed = True
        if self._host is not None:
            self._host.shutdown.emit()


class ChatGPTVoiceSession:
    def __init__(self, request, account, peer, *, connect_voice=None, close_timeout_seconds=3.0):
        if not math.isfinite(close_timeout_seconds) or close_timeout_seconds <= 0:
            raise ValueError('ChatGPT voice close timeout must be finite and positive')
        self._request = request
        self._account = account
        self._peer = peer
        self._cancel = threading.Event()
        self._ready = threading.Event()
        self._drained = threading.Event()
        self._lock = threading.RLock()
        self._failure = None
        self._callbacks = None
        self._client = None
        self._thread_id = None
        self._events_context = None
        self._monitor = None
        self._partial = ''
        self._segments = []
        self._last_transcript = 0.0
        self._voiced_audio_serial = 0
        self._final_audio_serial = 0
        self._closed = False
        self._close_lock = threading.Lock()
        self._close_timeout_seconds = close_timeout_seconds
        self._client_released = False
        self._remote_stop_attempted = False
        self._connect_voice = connect_voice or _connect_voice

    def start(self, callbacks):
        self._callbacks = callbacks
        account_client = self._account.client(cancelled=self._cancel.is_set)
        account = account_client.request('account/read', {'refreshToken': False}, cancelled=self._cancel.is_set).get('account')
        if not isinstance(account, dict) or account.get('type') != 'chatgpt':
            raise RuntimeError('Sign in to ChatGPT in Screph LLM settings first')
        self._client = self._connect_voice(self._account, cancelled=self._cancel.is_set)
        self._events_context = self._client.events()
        events = self._events_context.__enter__()
        self._thread_id = self._client.request('thread/start', {
            'ephemeral': True, 'approvalPolicy': 'never', 'sandbox': 'read-only',
            'environments': [], 'dynamicTools': [],
        }, cancelled=self._cancel.is_set)['thread']['id']
        self._peer.open()
        self._monitor = threading.Thread(target=self._run, args=(events,), name='chatgpt-voice', daemon=True)
        self._monitor.start()
        deadline = time.monotonic() + 30
        while not self._ready.wait(.05):
            self._check()
            if time.monotonic() >= deadline:
                raise TimeoutError('ChatGPT voice connection timed out')
        self._check()

    def _check(self):
        if self._cancel.is_set():
            raise RuntimeError('ChatGPT voice cancelled')
        if self._failure is not None:
            raise self._failure

    def _fail(self, message):
        with self._lock:
            if self._failure is not None or self._cancel.is_set():
                return
            self._failure = RuntimeError(message)
        if self._callbacks is not None:
            self._callbacks.on_error(self._failure)

    def _run(self, events):
        try:
            while not self._cancel.is_set():
                try:
                    peer_event = self._peer.events.get_nowait()
                except queue.Empty:
                    peer_event = {}
                kind = peer_event.get('type')
                if kind == 'offer':
                    self._client.request('thread/realtime/start', {
                        'threadId': self._thread_id, 'version': 'v3', 'outputModality': 'audio',
                        'transport': {'type': 'webrtc', 'sdp': peer_event['sdp']},
                        'includeStartupContext': False, 'clientManagedHandoffs': True,
                        'flushTranscriptTailOnSessionEnd': False,
                        'prompt': 'You help with speech dictation. Briefly acknowledge each utterance. Never delegate tasks or use tools.',
                    }, timeout=20, cancelled=self._cancel.is_set)
                elif kind == 'ready':
                    self._ready.set()
                elif kind == 'drained':
                    self._drained.set()
                elif kind in {'error', 'closed'}:
                    self._fail(
                        'ChatGPT audio delivery fell behind the application UI'
                        if peer_event.get('reason') == 'queue_overflow'
                        else 'ChatGPT voice media connection failed'
                    )
                    return
                try:
                    method, params = events.get(timeout=.05)
                except queue.Empty:
                    if not self._client.running:
                        self._fail('Codex disconnected during voice recognition')
                        return
                    continue
                if method in {'screph/disconnected', 'screph/overflow', 'screph/toolRejected'}:
                    self._fail('ChatGPT voice connection ended or requested an unsupported tool')
                    return
                if params.get('threadId') != self._thread_id:
                    continue
                if method == 'thread/realtime/sdp':
                    self._peer.answer(params['sdp'])
                elif method in {'thread/realtime/error', 'thread/realtime/closed'}:
                    # Upstream bodies may contain account data; do not log or
                    # publish them through the voice diagnostic/transcript UI.
                    self._fail('ChatGPT voice is unavailable for this account or Codex version')
                    return
                elif method == 'turn/started':
                    turn_id = (params.get('turn') or {}).get('id')
                    if turn_id:
                        self._client.request('turn/interrupt', {'threadId': self._thread_id, 'turnId': turn_id}, timeout=3)
                    self._fail('Unexpected assistant task during ChatGPT dictation')
                    return
                elif method == 'model/rerouted':
                    self._fail('ChatGPT changed the requested model during dictation')
                    return
                else:
                    self._transcript(method, params)
        except Exception:
            self._fail('ChatGPT voice transport failed')

    def _transcript(self, method, params):
        if params.get('role') != 'user' or self._cancel.is_set():
            return
        with self._lock:
            if method == 'thread/realtime/transcript/delta':
                delta = params.get('delta')
                if not isinstance(delta, str):
                    raise ValueError('Invalid transcript delta')
                self._partial += delta
                text = self._partial
            elif method == 'thread/realtime/transcript/done':
                text = params.get('text')
                if not isinstance(text, str):
                    raise ValueError('Invalid final transcript')
                self._partial = ''
                if text.strip():
                    self._segments.append(text.strip())
                    self._final_audio_serial = self._voiced_audio_serial
            else:
                return
            if len(self._partial) + sum(map(len, self._segments)) > self._request.max_transcript_chars:
                raise ValueError('ChatGPT transcript limit exceeded')
            self._last_transcript = time.monotonic()
            if method.endswith('/delta'):
                self._callbacks.on_partial(text)
            elif text.strip():
                self._callbacks.on_segment_final(text.strip())

    def submit_audio(self, frame):
        self._check()
        # A final transcript may belong to an earlier utterance. If speech
        # follows it, keep waiting for another final instead of committing the
        # old text as the entire recording. This is a safeguard, not a server
        # acknowledgement that all uploaded audio was transcribed.
        if _has_voiced_pcm(frame.payload):
            with self._lock:
                self._voiced_audio_serial += 1
        self._peer.push(frame.payload)

    def finish_input(self, *, captured_audio, audio_format):
        self._check()
        self._peer.finish()
        deadline = time.monotonic() + 15
        drained_at = None
        while time.monotonic() < deadline:
            self._check()
            if self._drained.is_set():
                drained_at = drained_at or time.monotonic()
                with self._lock:
                    if (
                        self._segments
                        and not self._partial
                        and self._final_audio_serial == self._voiced_audio_serial
                        and time.monotonic() - max(drained_at, self._last_transcript) >= 2
                    ):
                        return ProviderFinalResult(' '.join(self._segments))
            self._cancel.wait(.05)
        with self._lock:
            if drained_at is not None and not self._segments and not self._partial:
                return ProviderFinalResult()
        raise TimeoutError('ChatGPT did not finalize the last speech segment')

    def cancel(self):
        self._cancel.set()
        self._peer.close()

    def request_cancel(self):
        # Called before service acquires the lifecycle lock: interrupt start
        # and finalization waits even while the GUI is closing synchronously.
        self.cancel()

    def close(self):
        if not self._close_lock.acquire(blocking=False):
            raise RuntimeError('ChatGPT voice cleanup is pending')
        try:
            if self._closed:
                return
            self._cancel.set()
            pending = False
            try:
                self._peer.close()
            except Exception:
                pending = True
            if self._client is not None and not self._client_released:
                if not self._remote_stop_attempted:
                    self._remote_stop_attempted = True
                    if self._thread_id and self._client.running:
                        for method in ('thread/realtime/stop', 'thread/unsubscribe'):
                            try:
                                self._client.request(method, {'threadId': self._thread_id}, timeout=3)
                            except Exception:
                                pass
                try:
                    self._client_released = self._client.close() is True
                except Exception:
                    pending = True
                pending = pending or not self._client_released
            monitor = self._monitor
            if monitor is not None and monitor is not threading.current_thread():
                monitor.join(timeout=self._close_timeout_seconds)
            monitor_stopped = monitor is None or not monitor.is_alive()
            if monitor_stopped and self._events_context is not None:
                try:
                    self._events_context.__exit__(None, None, None)
                except Exception:
                    pending = True
                else:
                    self._events_context = None
            try:
                peer_closed = self._peer.wait_closed(self._close_timeout_seconds)
            except Exception:
                peer_closed = False
            if pending or not monitor_stopped or not peer_closed:
                raise RuntimeError('ChatGPT voice cleanup is pending')
            self._callbacks = None
            self._closed = True
        finally:
            self._close_lock.release()


def _connect_voice(account, *, cancelled):
    from runtime.agent_hosts.codex.service import connect

    return connect(executable=account.executable, home=account.home, role='voice', cancelled=cancelled)


def _has_voiced_pcm(payload: bytes) -> bool:
    samples = array('h')
    samples.frombytes(payload)
    # A single microphone spike must not turn otherwise quiet trailing audio
    # into a new utterance that times out waiting for another final segment.
    return bool(samples) and sum(sample * sample for sample in samples) >= (
        len(samples) * 700 * 700
    )
