"""Localized CNC chapters keep exact source provenance and frozen locales."""
from hashlib import sha256
import pytest

from application_test_lab.cnc_vision.demo import document, scene_rows
from application_test_lab.cnc_vision.localization import locales


@pytest.mark.parametrize('ui,speech', [('ru-RU','ru-RU'), ('en-US','en-US'), ('zh-CN','zh-CN')])
def test_localized_chapters_cover_the_same_49_scenes(ui, speech):
    assert locales({'ui_locale':ui}) == (ui,speech)
    for flags,count in (({'module_cycle':True},37), ({'calibration_only':True},6), ({'table_only':True},6)):
        actual=scene_rows({**flags,'ui_locale':ui})
        assert len(actual)==count
        assert all(row['speech'].strip() and row['visual'].strip() for row in actual)
    if ui != 'ru-RU':
        for module in (False,True):
            source=document(module)
            translated=document(module,ui)
            for key,row in translated['scenes'].items():
                for field in ('speech','visual'):
                    assert row['source_'+field+'_sha256']==sha256(source['scenes'][key][field].encode()).hexdigest()


def test_locale_mismatch_and_untranslated_historical_route_are_rejected():
    with pytest.raises(ValueError,match='must match'):
        locales({'ui_locale':'en-US','narration_locale':'ru-RU'})
    with pytest.raises(ValueError,match='no complete localized screenplay'):
        scene_rows({'ui_locale':'en-US','module_cycle':True,'integration_only':True})


def test_auto_voice_uses_explicit_ui_before_worker_preflight(monkeypatch):
    from application_test_lab import narration_locales as owner
    monkeypatch.setattr(owner,'current_narration_locale',lambda:'ru-RU')
    assert owner.narration_locale_for_parameters({'narration_locale':'auto','ui_locale':'en-US'})=='en-US'
    assert owner.narration_locale_for_parameters({'ui_locale':'zh-CN'})=='zh-CN'
    assert owner.narration_locale_for_parameters({})=='ru-RU'
    assert owner.narration_locale_for_parameters({'narration_locale':'en-US'})=='en-US'
