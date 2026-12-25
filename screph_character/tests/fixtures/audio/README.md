# Compressed Audio for Tests

`syllables.mp3` is a six-second synthetic signal: quiet and loud
harmonics with pauses. It contains no speech, recordings of people or third-party materials.
This is test-only input for the real Qt MP3 decoder/player, not an example of product
voice-over. Provenance, parameters and SHA-256 are kept in `provenance.json`.

The file is stored together with the tests: a normal run requires no network, installed
demonstration voice-over or FFmpeg. A missing/damaged file is a
fixture error, not a reason to skip the check.

Reproduction with the existing local FFmpeg (without installation or downloading):

```powershell
.\.venv\Scripts\python.exe screph_character/tests/fixtures/audio/generate.py --ffmpeg .venv/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe
```

The encoder version affects the binary hash; after an intentional regeneration, real
decoding, duration, pauses and energy changes must be checked.
