import json
from pathlib import Path


def test_tracked_vosk_bootstrap_cache_omits_md5_fields():
    payload = json.loads(
        Path("voice_control/ui/vosk_models_cache.json").read_text(encoding="utf-8")
    )

    assert isinstance(payload, list)
    assert payload
    assert all("md5" not in item for item in payload)
