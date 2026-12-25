"""Acoustic and playback lifecycle regressions for audio-driven animation."""
import wave

import numpy as np
import pytest


from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from screph_character.lip_sync import LipSyncController, MouthPose, SpeechTrack
from screph_character.tests.audio_fixture import compressed_audio


def write_wav(path, samples, *, width=2, rate=24000):
    samples = np.asarray(samples)
    channels = 1 if samples.ndim == 1 else samples.shape[1]
    integers = np.rint(samples * (2 ** (width * 8 - 1) - 1)).astype(np.int32).flatten()
    if width == 1:
        raw = (integers + 128).astype(np.uint8).tobytes()
    elif width == 3:
        raw = np.stack([(integers >> shift) & 255 for shift in (0, 8, 16)], axis=1).astype(np.uint8).tobytes()
    else:
        raw = integers.astype(f"<i{width}").tobytes()
    with wave.open(str(path), "wb") as target:
        target.setparams((channels, width, rate, 0, "NONE", "not compressed"))
        target.writeframes(raw)
    return path


def voice_sample():
    time = np.arange(24000 * 3) / 24000
    signal = np.sin(2 * np.pi * 330 * time)
    amplitude = np.where((time >= .3) & (time < .85), .035,
                        np.where((time >= 1.25) & (time < 2.2), .5, 0))
    return signal * amplitude


def test_energy_pauses_and_smooth_syllables(tmp_path):
    track = SpeechTrack.from_wav(write_wav(tmp_path / "syllables.wav", voice_sample()))
    assert track.at(.1) == MouthPose()
    assert .1 < track.at(.6).opening < track.at(1.6).opening - .25
    assert track.at(1.1).opening == 0
    assert track.at(2.5).opening == 0
    assert track.at(-1) == track.at(3) == MouthPose()
    assert np.max(np.abs(np.diff(track.opening))) < .45  # no abrupt jaw jumps
    # Seeking samples the same curve; it cannot depend on previous frame history.
    before = track.at(.6)
    track.at(2.0)
    assert track.at(.6) == before


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_pcm_formats_and_opposite_phase_stereo(tmp_path, width):
    mono = voice_sample()
    stereo = np.column_stack([mono, -mono])
    track = SpeechTrack.from_wav(write_wav(tmp_path / "stereo.wav", stereo, width=width))
    assert track.at(1.6).opening > .85
    assert track.at(1.1).opening == 0


def test_spectral_balance_changes_shape_without_claiming_phonemes(tmp_path):
    time = np.arange(24000) / 24000
    low = SpeechTrack.from_wav(write_wav(tmp_path / "low.wav", .4 * np.sin(2*np.pi*330*time)))
    mid = SpeechTrack.from_wav(write_wav(tmp_path / "mid.wav", .4 * np.sin(2*np.pi*1600*time)))
    hiss = SpeechTrack.from_wav(write_wav(tmp_path / "hiss.wav", .4 * np.sin(2*np.pi*5200*time)))
    assert low.at(.5).width < mid.at(.5).width - .15
    assert hiss.at(.5).opening < mid.at(.5).opening - .25


def test_silence_and_corrupt_file_are_not_fake_speech(tmp_path):
    silent = SpeechTrack.from_wav(write_wav(tmp_path / "quiet.wav", np.zeros(24000)))
    assert all(silent.at(t) == MouthPose() for t in (0, .3, .9))
    broken = tmp_path / "bad.wav"
    broken.write_bytes(b"not audio")
    with pytest.raises((wave.Error, EOFError)):
        SpeechTrack.from_wav(broken)


def test_real_player_pause_seek_restart_and_source_switch(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget
    host = QWidget(); qtbot.addWidget(host)
    path = write_wav(tmp_path / "voice.wav", voice_sample())
    silence = write_wav(tmp_path / "silence.wav", np.zeros(24000 * 3))
    output = QAudioOutput(host); output.setMuted(True)
    player = QMediaPlayer(host); player.setAudioOutput(output)
    sync = LipSyncController(player, host)
    sync.prepare(path); sync.prepare(silence)
    try:
        player.setSource(QUrl.fromLocalFile(str(path)))
        player.play()
        qtbot.waitUntil(lambda: player.position() >= 400, timeout=5000)
        assert not sync.error and sync.sample().opening > .1
        player.pause()
        assert sync.sample() == MouthPose()
        paused = player.position()
        qtbot.wait(130)
        assert player.position() == paused and sync.sample() == MouthPose()
        player.setPosition(1000)
        player.play()
        qtbot.waitUntil(lambda: player.playbackState() == QMediaPlayer.PlayingState)
        assert sync.sample().opening == 0
        player.setPosition(1550)
        qtbot.waitUntil(lambda: sync.sample().opening > .8, timeout=3000)
        player.setPlaybackRate(1.5)
        # Wait for the backend to render beyond the seek, not just for Qt's
        # immediately updated position property, before the next transport action.
        qtbot.waitUntil(lambda: player.position() >= 1700, timeout=3000)
        assert sync.sample().opening > .8
        player.stop()
        assert sync.sample() == MouthPose()
        player.setSource(QUrl.fromLocalFile(str(silence)))
        player.play()
        qtbot.waitUntil(lambda: player.position() >= 100, timeout=3000)
        assert sync.sample() == MouthPose()
        player.stop()
        player.setSource(QUrl.fromLocalFile(str(path)))
        player.play()
        player.setPosition(2700)
        qtbot.waitUntil(lambda: player.mediaStatus() == QMediaPlayer.EndOfMedia, timeout=5000)
        assert sync.sample() == MouthPose()
        sync.close()
        assert sync.sample() == MouthPose()
    finally:
        player.stop()
        sync.close()


def test_player_destruction_and_unprepared_source(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget
    host = QWidget(); qtbot.addWidget(host)
    player = QMediaPlayer(host)
    sync = LipSyncController(player, host)
    path = write_wav(tmp_path / "unprepared.wav", voice_sample())
    player.setSource(QUrl.fromLocalFile(str(path)))
    assert sync.error and sync.sample() == MouthPose()
    sync.prepare(path)
    assert not sync.error
    player.deleteLater()
    qtbot.waitUntil(lambda: sync.player is None)
    assert sync.sample() == MouthPose()
    sync.close()


def test_mp3_is_decoded_without_delaying_playback_and_tracks_the_real_player(qtbot):
    from PySide6.QtWidgets import QWidget
    host = QWidget()
    qtbot.addWidget(host)
    player = QMediaPlayer(host)
    output = QAudioOutput(host)
    output.setVolume(0)
    player.setAudioOutput(output)
    sync = LipSyncController(player, host)
    path = compressed_audio()
    player.setSource(QUrl.fromLocalFile(str(path)))
    player.play()
    try:
        assert sync.prepare(path) is None
        assert player.source().toLocalFile().replace('\\', '/') == str(path).replace('\\', '/')
        qtbot.waitUntil(lambda: sync._track is not None or bool(sync.error), timeout=5000)
        assert not sync.error and sync._track.duration == pytest.approx(6, abs=.15)
        assert sync._track.at(.1) == MouthPose()
        assert sync._track.at(.6).opening < sync._track.at(1.6).opening - .25
        # Lossy MP3 can leave sub-threshold spectral residue in a silent span.
        assert sync._track.at(2.7).opening == 0
        assert sync._track.at(2.7).width == pytest.approx(1, abs=.001)
        qtbot.waitUntil(lambda: sync.sample().opening > .08, timeout=4000)
        player.pause()
        assert sync.sample() == MouthPose()
        track = sync._track
        assert sync.prepare(path) is track
    finally:
        player.stop()
        sync.close()


def test_closing_during_compressed_audio_decode_cancels_output_and_releases_the_job(qtbot):
    from PySide6.QtWidgets import QWidget
    host = QWidget()
    qtbot.addWidget(host)
    sync = LipSyncController(QMediaPlayer(host), host)
    sync.prepare(compressed_audio())
    job = next(iter(sync._pending.values()))
    sync.close()
    assert job._closed
    from shiboken6 import isValid
    qtbot.waitUntil(lambda: not isValid(job), timeout=5000)
    assert not sync._pending and sync.sample() == MouthPose()


def test_invalid_compressed_audio_reports_failure_and_releases_decoder(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from shiboken6 import isValid
    from screph_character.lip_sync import player as player_module

    # Qt may reject malformed input synchronously inside start(). Observe the
    # real decoder before starting it; do not assume a pending job still exists
    # when prepare() returns or mistake the player's own error for decode proof.
    decoder_type = player_module.SpeechDecoder
    jobs, errors = [], []

    def observe_decoder(*args, **kwargs):
        job = decoder_type(*args, **kwargs)
        job.failed.connect(errors.append)
        jobs.append(job)
        return job

    monkeypatch.setattr(player_module, "SpeechDecoder", observe_decoder)

    host = QWidget()
    qtbot.addWidget(host)
    path = tmp_path / "invalid.mp3"
    path.write_bytes(b"This is deliberately not encoded audio.")
    player = QMediaPlayer(host)
    sync = LipSyncController(player, host)
    player.setSource(QUrl.fromLocalFile(str(path)))
    try:
        assert sync.prepare(path) is None
        job, = jobs
        qtbot.waitUntil(lambda: not sync._pending and not isValid(job), timeout=5000)
        assert errors and sync.error
        assert sync._track is None and not sync._tracks
        assert sync.sample() == MouthPose()
    finally:
        player.stop()
        sync.close()
