import pytest


pytest.importorskip("pyaudio")

from voice_control.microphone.qt_audio_capture import _clean_audio_log_text


def test_audio_log_text_repairs_cp1251_mojibake_device_name():
    raw_name = (
        "РџРµСЂРµРЅР°Р·РЅР°С‡РµРЅРёРµ "
        "Р·РІСѓРєРѕРІС‹С… СѓСЃС‚СЂ. - Input"
    )

    assert _clean_audio_log_text(raw_name) == "Переназначение звуковых устр. - Input"
