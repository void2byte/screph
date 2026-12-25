"""Self-contained compressed input; independent of installed narration packs."""
import hashlib
import json
from pathlib import Path
import shutil


def compressed_audio():
    directory = Path(__file__).parent / "fixtures" / "audio"
    path = directory / "syllables.mp3"
    metadata = json.loads((directory / "provenance.json").read_text(encoding="utf-8"))
    payload = path.read_bytes()
    assert payload[:4] != b"RIFF", "Compressed-audio regression must exercise the asynchronous decoder"
    assert hashlib.sha256(payload).hexdigest() == metadata["sha256"], "MP3 fixture integrity mismatch"
    return path.resolve()


def narration_bundle(directory):
    from application_test_lab.narration import text_key

    directory.mkdir(parents=True, exist_ok=True)
    source = compressed_audio()
    path = directory / source.name
    shutil.copyfile(source, path)
    text = "Синтетический звуковой сигнал для проверки синхронизации."
    manifest = {"locale": "ru-RU", "clips": {text_key(text): {
        "text": text, "file": path.name, "duration_seconds": 6,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }}}
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return directory, text
