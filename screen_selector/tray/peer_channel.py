"""A small local channel between Screph instances of one user.

Every instance listens on a local socket named after its process. A peer sends
one bounded JSON line and gets one back; the operations are a finite set
decided by the endpoint's handler. The channel carries no project data, keys
or credentials: it exists so that instances that all observe the same global
shortcut can agree which window acts on it.
"""

from __future__ import annotations

import json
import logging
import os
import re

from PySide6.QtCore import QDir, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)

PEER_PREFIX = "screph-peer-"
MAX_MESSAGE_BYTES = 8192
MAX_PEERS = 32
CONNECTION_TIMEOUT_MS = 2000
_NAME = re.compile(r"screph-peer-[0-9]{1,10}\Z")
_WINDOWS_PIPES = "\\\\.\\pipe\\"


def own_endpoint_name(pid: int | None = None) -> str:
    return f"{PEER_PREFIX}{os.getpid() if pid is None else int(pid)}"


def peer_endpoint_names(own: str = "") -> list[str]:
    """Endpoints of the other instances that are listening now.

    The names come from the operating system's own list of local sockets, so
    instances started with different settings folders still find each other.
    """
    try:
        if os.name == "nt":
            names = os.listdir(_WINDOWS_PIPES)
        else:
            names = QDir(QDir.tempPath()).entryList([PEER_PREFIX + "*"], QDir.Filter.System | QDir.Filter.Files)
    except OSError:
        logger.info("Peer endpoints could not be listed", exc_info=True)
        return []
    return sorted(name for name in set(names) if _NAME.fullmatch(name) and name != own)[:MAX_PEERS]


def _decode(raw: bytes):
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


class PeerEndpoint(QObject):
    """This instance's side of the channel: one request line in, one answer line out."""

    def __init__(self, handler, *, name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._handler = handler
        self.name = name or own_endpoint_name()
        self._server = QLocalServer(self)
        # Only the same user may connect.
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept)

    def listen(self) -> bool:
        if self._server.isListening():
            return True
        if os.name != "nt":
            QLocalServer.removeServer(self.name)  # a socket file left by a crashed process with this PID
        if not self._server.listen(self.name):
            logger.warning("Peer endpoint is not listening: %s", self._server.errorString())
            return False
        return True

    def close(self) -> None:
        self._server.close()

    def _accept(self) -> None:
        while self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            buffer = bytearray()
            timer = QTimer(connection)
            timer.setSingleShot(True)
            timer.timeout.connect(connection.abort)
            timer.start(CONNECTION_TIMEOUT_MS)
            connection.disconnected.connect(connection.deleteLater)
            connection.readyRead.connect(
                lambda connection=connection, buffer=buffer: self._read(connection, buffer))

    def _read(self, connection, buffer: bytearray) -> None:
        buffer.extend(bytes(connection.readAll()))
        if b"\n" not in buffer:
            if len(buffer) > MAX_MESSAGE_BYTES:
                connection.abort()
            return
        request = _decode(bytes(buffer).split(b"\n", 1)[0][:MAX_MESSAGE_BYTES])
        buffer.clear()
        try:
            answer = self._handler(request) if request is not None else None
        except Exception:
            logger.exception("Peer request failed")
            answer = None
        connection.write(_encode(answer if isinstance(answer, dict) else {"error": "rejected"}))
        connection.flush()
        connection.disconnectFromServer()


class PeerRequest(QObject):
    """Ask several peers the same question at once and collect what arrives in time."""

    finished = Signal(object)  # {endpoint name: answer dict or None}

    def __init__(self, names, payload: dict, *, timeout_ms: int = 300, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._payload = _encode(payload)
        self._answers: dict[str, dict | None] = {name: None for name in names}
        self._open: dict[str, tuple[QLocalSocket, bytearray]] = {}
        self._done = False
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.setInterval(int(timeout_ms))
        self._deadline.timeout.connect(self._finish)

    def start(self) -> None:
        if not self._answers:
            QTimer.singleShot(0, self._finish)
            return
        for name in self._answers:
            socket, buffer = QLocalSocket(self), bytearray()
            self._open[name] = (socket, buffer)
            socket.connected.connect(lambda socket=socket: (socket.write(self._payload), socket.flush()))
            socket.readyRead.connect(lambda name=name: self._read(name))
            socket.errorOccurred.connect(lambda _error, name=name: self._close(name))
            socket.disconnected.connect(lambda name=name: self._close(name))
            socket.connectToServer(name)
        self._deadline.start()

    def _read(self, name: str) -> None:
        entry = self._open.get(name)
        if entry is None:
            return
        socket, buffer = entry
        buffer.extend(bytes(socket.readAll()))
        if b"\n" in buffer:
            self._answers[name] = _decode(bytes(buffer).split(b"\n", 1)[0][:MAX_MESSAGE_BYTES])
            self._close(name)
        elif len(buffer) > MAX_MESSAGE_BYTES:
            self._close(name)

    def _close(self, name: str) -> None:
        entry = self._open.pop(name, None)
        if entry is not None:
            entry[0].abort()
            entry[0].deleteLater()
        if not self._open:
            self._finish()

    def _finish(self) -> None:
        if self._done:
            return
        self._done = True
        self._deadline.stop()
        for socket, _buffer in list(self._open.values()):
            socket.abort()
            socket.deleteLater()
        self._open.clear()
        self.finished.emit(dict(self._answers))
        self.deleteLater()


__all__ = ["MAX_MESSAGE_BYTES", "PEER_PREFIX", "PeerEndpoint", "PeerRequest", "own_endpoint_name",
           "peer_endpoint_names"]
