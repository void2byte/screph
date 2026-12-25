"""GUI-thread WebRTC transport for PCM supplied by the voice capture owner.

The page has no microphone permission, cookies, credentials or remote content.
Codex owns signalling/authentication; this off-the-record peer owns media only.
"""
from __future__ import annotations

import base64
import json
import queue
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings


_PAGE = r'''<!doctype html><script>
const report = value => console.log('SCREPH_PEER:' + JSON.stringify(value));
let pc, context, destination, channel, nextTime = 0;
async function openPeer() {
  pc = new RTCPeerConnection();
  context = new AudioContext({sampleRate: 24000});
  destination = context.createMediaStreamDestination();
  pc.addTrack(destination.stream.getAudioTracks()[0], destination.stream);
  channel = pc.createDataChannel('oai-events');
  channel.onopen = () => report({type: 'ready'});
  channel.onclose = () => report({type: 'closed'});
  pc.onconnectionstatechange = () => {
    if (['failed', 'closed', 'disconnected'].includes(pc.connectionState))
      report({type: 'error'});
  };
  // Remote assistant audio is deliberately never connected to a speaker.
  await context.resume();
  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  report({type: 'offer', sdp: offer.sdp});
}
async function acceptAnswer(sdp) {
  await pc.setRemoteDescription({type: 'answer', sdp});
}
function pushPcm(encoded) {
  if (!context || context.state !== 'running') throw new Error('Audio unavailable');
  const raw = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
  const pcm = new DataView(raw.buffer);
  const buffer = context.createBuffer(1, raw.length / 2, 24000);
  const samples = buffer.getChannelData(0);
  for (let i = 0; i < samples.length; i++) samples[i] = pcm.getInt16(i * 2, true) / 32768;
  nextTime = Math.max(nextTime, context.currentTime + 0.04);
  if (nextTime - context.currentTime > 3) throw new Error('Audio queue overflow');
  const source = context.createBufferSource(); source.buffer = buffer;
  source.connect(destination); source.onended = () => source.disconnect();
  source.start(nextTime); nextTime += buffer.duration;
}
function finishInput() {
  setTimeout(() => report({type: 'drained'}), Math.max(0, nextTime - context.currentTime) * 1000);
}
function closePeer() {
  if (channel) channel.close();
  if (pc) pc.close();
  if (destination) destination.stream.getTracks().forEach(track => track.stop());
  if (context) context.close();
}
openPeer().catch(() => report({type: 'error'}));
</script>'''


class WebRTCPeerHandle:
    """Worker-side bounded mailbox; never calls Qt/WebEngine directly."""

    def __init__(self, host):
        self._host = host
        self.events: queue.Queue = queue.Queue(maxsize=32)
        self._lock = threading.Lock()
        self._audio: list[bytes] = []
        self._audio_bytes = 0
        self._closed = False
        self._finishing = False
        self._disposed = threading.Event()

    def open(self):
        self._host.command.emit(self, 'open', '')

    def answer(self, sdp: str):
        self._host.command.emit(self, 'answer', sdp)

    def push(self, pcm: bytes):
        with self._lock:
            if self._closed or self._finishing:
                raise RuntimeError('ChatGPT audio input is closed')
            if len(pcm) % 2:
                raise ValueError('ChatGPT audio frame is not PCM16 aligned')
            if self._audio_bytes + len(pcm) > 3 * 48000:
                raise RuntimeError('ChatGPT audio delivery fell behind the application UI')
            self._audio.append(pcm)
            self._audio_bytes += len(pcm)

    def finish(self):
        with self._lock:
            self._finishing = True

    def close(self):
        with self._lock:
            self._closed = True
            self._audio.clear()
            self._audio_bytes = 0
        self._host.command.emit(self, 'close', '')

    def wait_closed(self, timeout):
        # GUI deletion can only progress after this caller returns to Qt.
        if QThread.currentThread() == self._host.thread():
            return self._disposed.is_set()
        return self._disposed.wait(timeout)

    def publish(self, event):
        if self._closed:
            return
        try:
            self.events.put_nowait(event)
        except queue.Full:
            # A bounded local peer emits only lifecycle events. Overflow is a
            # transport failure, never a reason to silently lose an event.
            self.events.get_nowait()
            self.events.put_nowait({'type': 'error'})


@dataclass
class _PeerResources:
    page: object = None
    profile: object = None
    timer: object = None
    closing: bool = False
    page_delete_requested: bool = False
    profile_delete_requested: bool = False


class QtWebRTCHost(QObject):
    command = Signal(object, str, str)
    shutdown = Signal()

    def __init__(self):
        app = QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError('ChatGPT voice requires the application GUI thread')
        super().__init__(app)
        self._peers = {}
        self.command.connect(self._dispatch)
        self.shutdown.connect(self._shutdown)

    @Slot()
    def _shutdown(self):
        for handle in tuple(self._peers):
            handle.close()
            self._close_peer(handle)

    def new_peer(self):
        return WebRTCPeerHandle(self)

    @Slot(object, str, str)
    def _dispatch(self, handle, operation, value):
        if operation == 'close':
            self._close_peer(handle)
            return
        state = self._peers.get(handle)
        if handle._closed or (state is not None and state.closing):
            return
        if operation == 'open':
            if handle in self._peers:
                return
            try:
                self._open_peer(handle)
            except Exception:
                handle.publish({'type': 'error'})
                self._close_peer(handle)
        elif operation == 'answer' and handle in self._peers:
            self._script(handle, 'acceptAnswer(' + json.dumps(value) + ')')

    def _open_peer(self, handle):
        class PeerPage(QWebEnginePage):
            def javaScriptConsoleMessage(self, level, message, line, source):
                if message.startswith('SCREPH_PEER:') and len(message) <= 65536:
                    try:
                        event = json.loads(message[12:])
                        if isinstance(event, dict):
                            handle.publish(event)
                    except (ValueError, TypeError):
                        handle.publish({'type': 'error'})

        state = _PeerResources()
        self._peers[handle] = state
        profile = state.profile = QWebEngineProfile(self)
        profile.destroyed.connect(lambda *_: self._resource_destroyed(handle, state, 'profile'))
        page = state.page = PeerPage(profile, self)
        page.destroyed.connect(lambda *_: self._resource_destroyed(handle, state, 'page'))
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        timer = state.timer = QTimer(page)
        timer.setInterval(40)
        timer.timeout.connect(lambda: self._drain(handle))
        page.loadFinished.connect(lambda ok: None if ok else handle.publish({'type': 'error'}))
        page.setHtml(_PAGE, QUrl('http://localhost/'))
        timer.start()

    def _script(self, handle, expression):
        state = self._peers.get(handle)
        if state is not None and not state.closing and state.page is not None:
            state.page.runJavaScript(
                'Promise.resolve().then(() => ' + expression
                + ").catch(error => report({type:'error', reason: "
                + "error && error.message === 'Audio queue overflow' ? "
                + "'queue_overflow' : 'media_error'}))"
            )

    def _drain(self, handle):
        with handle._lock:
            if handle._closed:
                return
            pcm = b''.join(handle._audio)
            handle._audio.clear()
            handle._audio_bytes = 0
            finishing = handle._finishing
        if pcm:
            self._script(handle, 'pushPcm(' + json.dumps(base64.b64encode(pcm).decode('ascii')) + ')')
        if finishing:
            self._peers[handle].timer.stop()
            self._script(handle, 'finishInput()')

    def _close_peer(self, handle):
        # Internal open failures revoke admission just like an explicit close.
        # A later queued open can never reuse an already disposed handle.
        with handle._lock:
            handle._closed = True
            handle._audio.clear()
            handle._audio_bytes = 0
        state = self._peers.get(handle)
        if state is None:
            handle._disposed.set()
            return
        state.closing = True
        if state.timer is not None:
            try:
                state.timer.stop()
            except Exception:
                pass
        if state.page is not None and not state.page_delete_requested:
            try:
                state.page.runJavaScript('closePeer()')
            except Exception:
                pass
            try:
                state.page.deleteLater()
            except Exception:
                return
            state.page_delete_requested = True
        if state.page is None and state.profile is not None and not state.profile_delete_requested:
            try:
                state.profile.deleteLater()
            except Exception:
                return
            state.profile_delete_requested = True
        if state.page is None and state.profile is None:
            self._peers.pop(handle, None)
            handle._disposed.set()

    def _resource_destroyed(self, handle, state, name):
        setattr(state, name, None)
        if name == 'page':
            state.timer = None
        if state.closing:
            self._close_peer(handle)
