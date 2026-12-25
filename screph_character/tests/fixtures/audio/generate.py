"""Recreate the synthetic MP3 fixture with an explicitly supplied local FFmpeg."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess


RATE = 24000
SECONDS = 6


def pcm_samples():
    # Quiet/loud syllables separated by silence exercise decoded energy,
    # transport and cancellation without containing recorded or synthesized speech.
    segments = ((.3, .85, .035), (1.25, 2.2, .5), (3.1, 5.3, .3))
    samples = bytearray()
    for index in range(RATE * SECONDS):
        time = index / RATE
        amplitude = 0.
        for start, end, level in segments:
            if start <= time < end:
                amplitude = level * min(1., (time - start) / .01, (end - time) / .01)
                break
        signal = .85 * math.sin(2 * math.pi * 330 * time) + .15 * math.sin(2 * math.pi * 1600 * time)
        samples.extend(struct.pack("<h", round(amplitude * signal * 32767)))
    return bytes(samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent)
    args = parser.parse_args()
    encoder = args.ffmpeg.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / "syllables.mp3"
    pcm = pcm_samples()
    command = [str(encoder), "-hide_banner", "-loglevel", "error", "-f", "s16le",
               "-ar", str(RATE), "-ac", "1", "-i", "pipe:0", "-map_metadata", "-1",
               "-fflags", "+bitexact", "-flags:a", "+bitexact", "-c:a", "libmp3lame",
               "-b:a", "64k", "-write_xing", "0", "-id3v2_version", "0", "-y", str(target)]
    subprocess.run(command, input=pcm, check=True, timeout=30)
    version = subprocess.run([str(encoder), "-version"], capture_output=True,
                             text=True, check=True, timeout=10).stdout.splitlines()[0]
    metadata = dict(origin="Procedural sine waves authored for Screph tests; no speech or third-party audio",
                    format="mp3", sample_rate=RATE, channels=1, duration_seconds=SECONDS,
                    encoder=version, pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                    sha256=hashlib.sha256(target.read_bytes()).hexdigest(), bytes=target.stat().st_size)
    (args.output / "provenance.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
