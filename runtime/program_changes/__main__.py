"""Commands for the person who runs a copy from sources: ``python -m runtime.program_changes``."""

from __future__ import annotations

import argparse
import sys

from screph_process.messages import translate

from .documents import ChangeRefused
from .overlay import check_base
from .startup import ROOT, SWITCH_OFF
from .store import (
    OFF_PERSON, OFF_REPLACED, OFF_START_FAILED, OFF_WITHDRAWN, ChangeRecord, ChangeStore, tree_revision,
)

PROGRAM = "python -m runtime.program_changes"


def _print(text: str = "") -> None:
    print(text, flush=True)


def _state_text(store: ChangeStore, record: ChangeRecord) -> str:
    if record.off_reason == OFF_WITHDRAWN:
        return translate("ProgramChangesConsole", "отозвано разработчиком")
    if not record.enabled:
        return {
            OFF_PERSON: translate("ProgramChangesConsole", "выключено"),
            OFF_REPLACED: translate("ProgramChangesConsole", "заменено другим изменением"),
            OFF_START_FAILED: translate("ProgramChangesConsole", "выключено: программа с ним не запустилась"),
        }.get(record.off_reason, translate("ProgramChangesConsole", "получено, ещё не включалось"))
    try:
        check_base(store.root, store.package(record.package))
    except ChangeRefused as error:
        if error.code == "base_changed":
            return translate("ProgramChangesConsole", "на паузе: файлы копии отличаются от тех, для которых оно сделано")
        if error.code == "change_already_included":
            return translate("ProgramChangesConsole", "уже есть в вашей версии")
        return translate("ProgramChangesConsole", "не действует: файл изменения не прошёл проверку ({code})").format(
            code=error.code)
    return translate("ProgramChangesConsole", "включено")


def show_list(store: ChangeStore) -> int:
    records = store.records()
    if not records:
        _print(translate("ProgramChangesConsole", "Полученных изменений нет."))
    for record in records:
        _print(translate("ProgramChangesConsole", "№ {number} «{title}», редакция {revision}: {state}").format(
            number=record.number, title=record.title, revision=record.revision, state=_state_text(store, record)))
    return 0


def turn_off(store: ChangeStore, number: int) -> int:
    records = [record for record in store.records() if record.number == number]
    if not records:
        _print(translate("ProgramChangesConsole", "По запросу № {number} изменений нет.").format(number=number))
        return 1
    enabled = [record for record in records if record.enabled]
    for record in enabled:
        store.disable(record.id)
    text = (translate("ProgramChangesConsole", "Изменение по запросу № {number} выключено. Перезапустите программу.")
            if enabled else translate("ProgramChangesConsole", "Изменение по запросу № {number} уже выключено."))
    _print(text.format(number=number))
    return 0


def show_identity(store: ChangeStore) -> int:
    _print(translate("ProgramChangesConsole", "Номер копии: {value}").format(value=store.installation()))
    _print(translate("ProgramChangesConsole", "Ревизия: {value}").format(
        value=tree_revision(store.root) or translate("ProgramChangesConsole", "неизвестна")))
    _print(translate("ProgramChangesConsole", "Папка изменений: {value}").format(value=store.folder))
    return 0


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=PROGRAM, description=translate(
        "ProgramChangesConsole", "Изменения, полученные для этой копии программы."))
    commands = parser.add_subparsers(dest="command", required=True, metavar=translate("ProgramChangesConsole", "команда"))
    commands.add_parser("list", help=translate("ProgramChangesConsole", "показать полученные изменения"))
    off = commands.add_parser("off", help=translate("ProgramChangesConsole", "выключить изменение"))
    off.add_argument("number", type=int, help=translate("ProgramChangesConsole", "номер запроса из списка"))
    commands.add_parser("identity", help=translate("ProgramChangesConsole", "показать номер этой копии"))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, store: ChangeStore | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # A console shows any letter; a file or a pipe could get an encoding without Russian ones.
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    arguments, store = _arguments(argv), store or ChangeStore(ROOT)
    try:
        if arguments.command == "list":
            return show_list(store)
        if arguments.command == "off":
            return turn_off(store, arguments.number)
        return show_identity(store)
    except (OSError, ChangeRefused) as error:
        _print(translate("ProgramChangesConsole", "Не удалось прочитать изменения этой копии: {error}\n"
                         "Запустить исходную программу: {command}").format(
            error=error, command=f"python main.py {SWITCH_OFF}"))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
