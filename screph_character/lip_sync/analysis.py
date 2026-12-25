"""Precompute small, seekable mouth curves from decoded PCM; no speech model needed.

Energy controls jaw opening. Spectral balance adds restrained rounding/spreading;
it is an acoustic approximation, not recognition of phonemes or spoken words.
PCM analysis runs once per source, never in paint/frame callbacks.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import wave

import numpy as np


@dataclass(frozen=True)
class MouthPose:
    opening: float = 0.0
    width: float = 1.0


def _pcm(raw: bytes, sample_width: int, channels: int) -> np.ndarray:
    if sample_width == 1:
        values = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128) / 128
    elif sample_width in (2, 4):
        values = np.frombuffer(raw, dtype=f"<i{sample_width}").astype(np.float64)
        values /= 2 ** (sample_width * 8 - 1)
    elif sample_width == 3:
        octets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = octets[:, 0] | (octets[:, 1] << 8) | (octets[:, 2] << 16)
        values = ((values ^ 0x800000) - 0x800000).astype(np.float64) / 0x800000
    else:
        raise ValueError("Lip sync requires 8/16/24/32-bit integer PCM WAV")
    return values.reshape(-1, channels)


def _smooth(values: np.ndarray, step: float, attack: float, release: float,
            initial: float = 0.0) -> np.ndarray:
    result = np.empty_like(values)
    previous = initial
    for index, target in enumerate(values):
        tau = attack if target > previous else release
        previous += (target - previous) * (1 - np.exp(-step / tau))
        result[index] = previous
    return result


@dataclass(frozen=True)
class SpeechTrack:
    duration: float
    step: float
    opening: np.ndarray
    width: np.ndarray

    @classmethod
    def from_wav(cls, path: str | Path) -> "SpeechTrack":
        with wave.open(str(path), "rb") as source:
            rate, channels = source.getframerate(), source.getnchannels()
            count, sample_width = source.getnframes(), source.getsampwidth()
            if source.getcomptype() != "NONE" or rate < 4000 or count == 0:
                raise ValueError("Lip sync requires nonempty uncompressed PCM WAV (>= 4 kHz)")
            raw = source.readframes(count)
            if len(raw) != count * channels * sample_width:
                raise ValueError("Incomplete PCM data in narration file")
        samples = _pcm(raw, sample_width, channels)
        return cls.from_samples(samples, rate)

    @classmethod
    def from_samples(cls, samples: np.ndarray, rate: int) -> "SpeechTrack":
        """Analyse decoded channels without depending on a container or codec."""
        samples = np.asarray(samples, dtype=np.float64)
        if (rate < 4000 or samples.ndim != 2 or not all(samples.shape)
                or not np.isfinite(samples).all()):
            raise ValueError("Lip sync requires finite nonempty PCM channels (>= 4 kHz)")
        count = len(samples)
        hop = max(1, round(rate * .010))
        window = max(4, round(rate * .025))
        step = hop / rate
        # Centred windows limit onset displacement to half a 25 ms window.
        padded = np.pad(samples, ((window // 2, window - window // 2), (0, 0)))
        frames = np.lib.stride_tricks.sliding_window_view(padded, window, axis=0)[::hop]
        taper = np.hanning(window)
        frequencies = np.fft.rfftfreq(window, 1 / rate)
        low = (frequencies >= 120) & (frequencies < 900)
        mid = (frequencies >= 900) & (frequencies < 2600)
        high = (frequencies >= 2600) & (frequencies <= 8000)
        energy, bands = [], []
        # Bound temporary FFT memory. Analyse channel powers separately so
        # opposite-phase stereo does not cancel an otherwise audible voice.
        for start in range(0, len(frames), 256):
            block = frames[start:start + 256]
            block = block - block.mean(axis=-1, keepdims=True)
            energy.append(np.sqrt(np.mean(block * block, axis=(1, 2))))
            power = np.abs(np.fft.rfft(block * taper, axis=-1)) ** 2
            power = power.mean(axis=1)
            bands.append(np.stack([power[:, mask].sum(axis=1)
                                   for mask in (low, mid, high)], axis=1))
        rms = np.concatenate(energy)
        spectrum = np.concatenate(bands)
        db = 20 * np.log10(np.maximum(rms, 1e-9))
        # Ignore the recording's noise floor, while retaining quiet syllables.
        gate = float(np.clip(np.percentile(db, 15) + 6, -55, -42))
        reference = max(-32.0, float(np.percentile(db, 95)))
        opening = np.clip((db - gate) / (reference - gate), 0, 1) ** 1.5
        fractions = spectrum / np.maximum(spectrum.sum(axis=1, keepdims=True), 1e-12)
        low_fraction, mid_fraction, high_fraction = fractions.T
        # Fricatives can have substantial energy without requiring a wide jaw.
        hiss = np.clip((high_fraction - .45) / .50, 0, 1)
        opening *= 1 - .55 * hiss
        width = np.clip(.94 - .16 * low_fraction + .15 * mid_fraction
                        + .12 * high_fraction, .76, 1.12)
        width = 1 + (width - 1) * np.clip(opening * 3, 0, 1)
        opening = _smooth(opening, step, .018, .045)
        opening[opening < .025] = 0
        width = _smooth(width, step, .045, .045, initial=1.0)
        opening.setflags(write=False)
        width.setflags(write=False)
        return cls(count / rate, step, opening, width)

    def at(self, seconds: float) -> MouthPose:
        if not np.isfinite(seconds) or seconds < 0 or seconds >= self.duration:
            return MouthPose()
        position = seconds / self.step
        left = min(int(position), len(self.opening) - 1)
        right = min(left + 1, len(self.opening) - 1)
        fraction = position - left
        return MouthPose(
            float(self.opening[left] + (self.opening[right] - self.opening[left]) * fraction),
            float(self.width[left] + (self.width[right] - self.width[left]) * fraction),
        )
