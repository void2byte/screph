"""Frozen interface/speech locales for the CNC presentation and its evidence."""
from hashlib import sha256
from pathlib import Path

from application_test_lab.narration_locales import narration_locale, speech_locale_for_ui


def locales(values):
    ui = narration_locale(values.get('ui_locale', 'ru-RU'))
    speech = ui if ui == 'zh-CN' else speech_locale_for_ui(ui)
    requested = values.get('narration_locale', 'auto')
    if requested not in ('auto', speech):
        raise ValueError('CNC narration must match the selected interface speech policy')
    return ui, speech


def configure(ex):
    """Use the existing translation owner; restore its language without persisting."""
    from i18n.translation_manager import get_translation_manager
    ui, speech = locales(ex.parameters)
    manager = get_translation_manager()
    original = manager.get_current_language()
    ex.audit.watch('cnc_interface_language', manager.get_current_language)
    ex.defer(manager.change_language, original, persist=False)
    if not manager.change_language(ui.replace('-', '_'), persist=False):
        raise RuntimeError('The selected CNC interface language could not be loaded')
    ex.parameters['narration_locale'] = speech
    root = Path(__file__).resolve().parents[2]
    files = [Path(__file__), Path(__file__).with_name('demo.py'),
             root/'i18n'/f"{ui.replace('-', '_')}_auto.qm"]
    if ui != 'ru-RU':
        files.append(root/'cnc_runtime/assets/i18n'/f"cnc_{ui.replace('-', '_')}.qm")
    for locale in {ui, speech}:
        suffix = '' if locale == 'ru-RU' else '.' + locale
        files += [root/'experiments/cnc_vision'/f'{stem}{suffix}.json'
                  for stem in ('speech', 'module-speech')]
    ex.final_evidence['localization'] = {
        'ui_locale': ui, 'speech_locale': speech,
        'sources': {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
                    for path in files},
    }
