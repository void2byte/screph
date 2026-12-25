"""Build standalone CNC catalogs from the translated owning Qt contexts.

Run after run_lupdate and translation review. These catalogs travel inside the
CNC package and never import the Screph translation manager at runtime.
"""
from __future__ import annotations

import argparse
import copy
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cnc_runtime.ui_sources import SOURCES
from i18n.tools.run_lrelease import compile_catalog


def extract_catalog(source: Path, target: Path) -> int:
    """Require every finite CNC message to have a reviewed translation."""
    original = ET.parse(source).getroot()
    available = {(ctx.findtext('name'), msg.findtext('source')): msg
                 for ctx in original.findall('context') for msg in ctx.findall('message')}
    output = ET.Element('TS', {'version': '2.1', 'language': original.attrib['language']})
    count = 0
    for context, sources in SOURCES.items():
        owner = ET.SubElement(output, 'context')
        ET.SubElement(owner, 'name').text = context
        for text in sources:
            message = available.get((context, text))
            translation = message.find('translation') if message is not None else None
            if (translation is None or translation.get('type') in ('unfinished', 'obsolete', 'vanished')
                    or not ''.join(translation.itertext()).strip()):
                raise ValueError(f'Missing CNC translation: {source.name}/{context}/{text}')
            saved = copy.deepcopy(message)
            for location in saved.findall('location'):
                saved.remove(location)
            owner.append(saved)
            count += 1
    ET.indent(output, space='    ')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
                      + ET.tostring(output, encoding='unicode') + '\n', encoding='utf-8')
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=Path(sys.executable).with_name(
        'pyside6-lrelease.exe' if sys.platform == 'win32' else 'pyside6-lrelease'))
    args = parser.parse_args(argv)
    if not args.compiler.is_file():
        parser.error(f'Qt translation compiler is missing: {args.compiler}')
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    for locale in ('en_US', 'zh_CN'):
        target = ROOT/'cnc_runtime/assets/i18n'/f'cnc_{locale}.ts'
        count = extract_catalog(ROOT/'i18n'/f'{locale}_auto.ts', target)
        compile_catalog(target, target.with_suffix('.qm'), compiler=args.compiler)
        print(f'{locale}: {count} standalone CNC messages')
    del app
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
