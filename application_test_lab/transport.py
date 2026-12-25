"""Bounded, same-user local JSONL transport for live and panel control servers."""

import logging
from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from .contracts import decode_message, encode_message

logger = logging.getLogger(__name__)


class LocalCommandServer(QObject):
    def __init__(self, *, server_name: str, parent=None):
        super().__init__(parent)
        if not server_name or len(server_name) > 120:
            raise ValueError("Application test server name is invalid")
        self.server_name = server_name
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept_connections)
        self._client = None
        self._buffer = bytearray()

    def hello_document(self) -> dict:
        raise NotImplementedError

    def _dispatch(self, document: dict) -> None:
        raise NotImplementedError

    def close(self) -> None:
        if self._client is not None:
            self._client.disconnectFromServer()
        if self._server.isListening():
            self._server.close()
            QLocalServer.removeServer(self.server_name)

    def listen(self) -> None:
        if not self._server.listen(self.server_name):
            raise RuntimeError(
                "Cannot start application test session: "
                + self._server.errorString()
            )
        logger.info("Application test session listening: %s", self.server_name)


    def _accept_connections(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            if self._client is not None and self._client.state() != (
                QLocalSocket.LocalSocketState.UnconnectedState
            ):
                socket.write(
                    encode_message(
                        {
                            "type": "error",
                            "error": "Another Test Lab client owns this session",
                        }
                    )
                )
                socket.flush()
                socket.disconnectFromServer()
                continue
            self._client = socket
            self._buffer.clear()
            socket.readyRead.connect(self._read_client)
            socket.disconnected.connect(self._client_disconnected)
            self._send(self.hello_document())

    def _client_disconnected(self) -> None:
        socket = self.sender()
        if socket is self._client:
            self._client = None
            self._buffer.clear()
        if socket is not None:
            socket.deleteLater()


    def _read_client(self) -> None:
        socket = self._client
        if socket is None:
            return
        self._buffer.extend(bytes(socket.readAll()))
        while b"\n" in self._buffer:
            line, _, remainder = self._buffer.partition(b"\n")
            self._buffer = bytearray(remainder)
            if not line:
                continue
            request_id = ""
            try:
                document = decode_message(bytes(line))
                request_id = str(document.get("request_id") or "")
                self._dispatch(document)
            except Exception as error:
                logger.exception("Invalid application test command")
                self._send(
                    {
                        "type": "response",
                        "request_id": request_id,
                        "ok": False,
                        "error": str(error),
                    }
                )
        if len(self._buffer) > 1024 * 1024:
            self._buffer.clear()
            socket.disconnectFromServer()


    def _respond(self, request_id: str, result: dict) -> None:
        self._send(
            {
                "type": "response",
                "request_id": request_id,
                "ok": True,
                "result": result,
            }
        )


    def _send(self, document: object) -> None:
        if not isinstance(document, dict):
            return
        socket = self._client
        if socket is None or socket.state() == (
            QLocalSocket.LocalSocketState.UnconnectedState
        ):
            return
        socket.write(encode_message(document))
        socket.flush()

