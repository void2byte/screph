"""Cancelable bounded speech transfer, running inside a preparation worker."""
from time import monotonic

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from utils.server_client import ServerClientError, assert_redirect_safe, assert_supported_download_url


def download_narration(*, url, destination, max_bytes, cancellation_callback,
                       allow_file_url=False, timeout_sec=60):
    assert_supported_download_url(url, allow_file_url=allow_file_url, label="Narration URL")
    manager = QNetworkAccessManager()
    deadline = monotonic() + timeout_sec
    current_url = url
    # The outer service owns removal of this exclusive temporary destination.
    with destination.open("xb") as output:
        for _hop in range(6):
            loop = QEventLoop()
            request = QNetworkRequest(QUrl(current_url))
            request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                                 QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
            request.setRawHeader(b"Accept-Encoding", b"identity")
            reply = manager.get(request)
            reply.setReadBufferSize(64 * 1024)
            timer = QTimer()
            timer.setInterval(50)
            received = 0
            failure = []

            def fail(error):
                if not failure:
                    failure.append(error)
                reply.abort()
                loop.quit()

            def checkpoint():
                try:
                    if cancellation_callback():
                        raise ServerClientError("Narration download cancelled")
                    if monotonic() >= deadline:
                        raise ServerClientError("Narration download deadline exceeded")
                except Exception as error:
                    fail(error)

            def consume():
                nonlocal received
                try:
                    checkpoint()
                    if failure:
                        return
                    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
                    if status is not None and 300 <= int(status) < 400:
                        # Redirect bodies have no role in the audio asset.
                        reply.readAll()
                        return
                    raw_length = bytes(reply.rawHeader(b"Content-Length")).decode("ascii")
                    if raw_length:
                        if not raw_length.isdecimal() or len(raw_length) > 20:
                            raise ServerClientError("Invalid narration Content-Length")
                        if int(raw_length) > max_bytes:
                            raise ServerClientError("Narration download exceeds size limit")
                    encoding = bytes(reply.rawHeader(b"Content-Encoding")).strip().lower()
                    if encoding not in {b"", b"identity"}:
                        raise ServerClientError("Narration download requires identity encoding")
                    while reply.bytesAvailable():
                        checkpoint()
                        if failure:
                            return
                        chunk = bytes(reply.read(min(64 * 1024, reply.bytesAvailable())))
                        received += len(chunk)
                        if received > max_bytes:
                            raise ServerClientError("Narration download exceeds size limit")
                        output.write(chunk)
                except Exception as error:
                    fail(error)

            reply.readyRead.connect(consume)
            reply.finished.connect(loop.quit)
            timer.timeout.connect(checkpoint)
            timer.start()
            checkpoint()
            if not failure and not reply.isFinished():
                loop.exec()
            timer.stop()
            consume()
            try:
                if failure:
                    raise failure[0]
                redirect = reply.attribute(QNetworkRequest.Attribute.RedirectionTargetAttribute)
                if redirect is not None:
                    following = reply.url().resolved(redirect).toString()
                    assert_supported_download_url(following, allow_file_url=allow_file_url, label="Narration redirect")
                    assert_redirect_safe(url, following)
                    current_url = following
                    continue
                assert_redirect_safe(url, reply.url().toString())
                status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
                if status is not None and not 200 <= int(status) < 300:
                    raise ServerClientError(f"Narration download HTTP status: {status}")
                if reply.error() != QNetworkReply.NetworkError.NoError:
                    raise ServerClientError(reply.errorString())
                raw_length = bytes(reply.rawHeader(b"Content-Length"))
                if raw_length and received != int(raw_length):
                    raise ServerClientError("Narration download is incomplete")
                return
            finally:
                reply.deleteLater()
    raise ServerClientError("Narration download exceeded redirect limit")
