from voice_control.screph_integration.waveform_capture import (
    WaveformCaptureFactory,
)
from voice_control.session import AudioFormat


class _Capture:
    def __init__(self) -> None:
        self.on_audio = None
        self.paused = False
        self.closed = False

    def start(self, on_audio, on_error) -> None:
        del on_error
        self.on_audio = on_audio

    def stop(self) -> None:
        pass

    def pause(self) -> bool:
        self.paused = True
        return True

    def resume(self) -> bool:
        self.paused = False
        return True

    def cancel(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _CaptureBackend:
    def __init__(self) -> None:
        self.capture = _Capture()
        self.closed = False

    def create(self, **_kwargs):
        return self.capture

    def close(self) -> None:
        self.closed = True


def _pcm16(*samples: int) -> bytes:
    return b"".join(
        int(sample).to_bytes(2, byteorder="little", signed=True)
        for sample in samples
    )


def test_waveform_capture_keeps_exact_six_chunk_style_pcm_tail():
    backend = _CaptureBackend()
    factory = WaveformCaptureFactory(
        backend=backend,
        chunk_frames=2,
        tail_chunks=2,
    )
    session = factory.create(
        session_id="waveform-session",
        audio_format=AudioFormat(),
        device_id=None,
    )
    received = []
    session.start(received.append, lambda _error: None)

    backend.capture.on_audio(_pcm16(1, 2))
    backend.capture.on_audio(_pcm16(3, 4))
    backend.capture.on_audio(_pcm16(5, 6))

    waveform_buffer = factory.get_waveform_buffer("waveform-session")
    assert waveform_buffer is not None
    assert waveform_buffer.get_tail_bytes(100) == _pcm16(3, 4, 5, 6)
    assert received == [
        _pcm16(1, 2),
        _pcm16(3, 4),
        _pcm16(5, 6),
    ]
    assert session.pause() is True
    assert backend.capture.paused is True
    assert session.resume() is True
    assert backend.capture.paused is False

    session.close()
    assert backend.capture.closed is True
    assert waveform_buffer.get_tail_bytes(100) == b""
    assert factory.get_waveform_buffer("waveform-session") is None
    factory.close()
    assert backend.closed is True
