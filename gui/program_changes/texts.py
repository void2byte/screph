"""Words for received changes: refusals, states and what a change consists of."""

from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from runtime.program_changes.documents import ProgramChange
from runtime.program_changes.store import OFF_PERSON, OFF_REPLACED, OFF_START_FAILED, OFF_WITHDRAWN

from .review import ReceivedChange

_WRONG_FILE = QT_TRANSLATE_NOOP("ProgramChanges", "Файл изменения составлен неверно. Напишите об этом в чат.")
_WRONG_REQUEST = QT_TRANSLATE_NOOP("ProgramChanges", "Эта копия программы не отправляла такой запрос.")
_WRONG_SIGNATURE = QT_TRANSLATE_NOOP(
    "ProgramChanges", "Подпись не подходит к этому файлу. Возможно, он повредился в пути.")
_WRONG_PATH = QT_TRANSLATE_NOOP(
    "ProgramChanges", "Изменение затрагивает файл, который нельзя менять таким способом.")
_NO_FILE = QT_TRANSLATE_NOOP("ProgramChanges", "Файла изменения нет на этом компьютере.")
_NO_ACCESS = QT_TRANSLATE_NOOP("ProgramChanges", "Не удалось прочитать или записать файлы изменений на диске.")

# Every code that runtime/program_changes can raise; tests/test_program_changes_gui.py compares the lists.
REFUSALS = {
    "request_invalid": QT_TRANSLATE_NOOP("ProgramChanges", "Запись о запросе на этом компьютере повреждена."),
    "request_unknown": _WRONG_REQUEST,
    "request_number_changed": QT_TRANSLATE_NOOP("ProgramChanges", "Номер запроса не такой, как при отправке."),
    "request_already_accepted": QT_TRANSLATE_NOOP("ProgramChanges", "Разработчик уже получил этот запрос."),
    "change_invalid": _WRONG_FILE,
    "change_module_invalid": _WRONG_FILE,
    "change_extension_invalid": _WRONG_FILE,
    "view_record_invalid": _WRONG_FILE,
    "signed_file_invalid": _WRONG_FILE,
    "json_invalid": _WRONG_FILE,
    "json_duplicate_key": _WRONG_FILE,
    "document_too_large": QT_TRANSLATE_NOOP("ProgramChanges", "Файл изменения слишком большой."),
    "path_invalid": _WRONG_PATH,
    "path_outside_program": _WRONG_PATH,
    "path_protected": _WRONG_PATH,
    "path_worker_entry": _WRONG_PATH,
    "extension_path_invalid": _WRONG_PATH,
    "signature_malformed": _WRONG_SIGNATURE,
    "signature_invalid": _WRONG_SIGNATURE,
    "signature_unknown_key": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Изменение подписано незнакомым ключом. Программа принимает только ключ разработчика."),
    "signature_scope": QT_TRANSLATE_NOOP("ProgramChanges", "Эта подпись сделана не для изменений программы."),
    "signature_without_person": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Разработчик не подтвердил подпись на своём ключе."),
    "trust_invalid": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Список ключей разработчика в этой копии программы повреждён."),
    "trust_not_configured": QT_TRANSLATE_NOOP(
        "ProgramChanges", "В этой копии программы нет ключа разработчика, поэтому она не принимает изменения."),
    "state_busy": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Список изменений занят другим окном программы. Повторите через несколько секунд."),
    "state_invalid": QT_TRANSLATE_NOOP("ProgramChanges", "Список полученных изменений повреждён."),
    "installation_invalid": QT_TRANSLATE_NOOP("ProgramChanges", "Номер этой копии программы повреждён."),
    "package_unknown": _NO_FILE,
    "package_missing": _NO_FILE,
    "package_unreadable": _NO_ACCESS,
    "package_damaged": QT_TRANSLATE_NOOP("ProgramChanges", "Файл изменения на этом компьютере повреждён."),
    "change_for_another_copy": QT_TRANSLATE_NOOP("ProgramChanges", "Изменение сделано для другой копии программы."),
    "change_for_another_request": QT_TRANSLATE_NOOP("ProgramChanges", "Изменение сделано для другого запроса."),
    "change_for_another_program": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Изменение подходит только программе, запущенной из исходных файлов."),
    "change_from_future": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Изменение подписано более поздним временем. Проверьте дату и время на компьютере."),
    "change_offer_expired": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Срок получения этого изменения прошёл. Попросите в чате прислать его снова."),
    "change_older_than_known": QT_TRANSLATE_NOOP(
        "ProgramChanges", "По этому запросу уже получено более новое изменение."),
    "change_id_reused": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Под этим же обозначением уже получено другое изменение. Напишите об этом в чат."),
    "change_unknown": QT_TRANSLATE_NOOP("ProgramChanges", "Этого изменения нет среди полученных."),
    "change_withdrawn": QT_TRANSLATE_NOOP("ProgramChanges", "Разработчик отозвал это изменение."),
    "change_overlaps": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Другое включённое изменение меняет ту же часть программы. Сначала выключите его."),
    "change_already_included": QT_TRANSLATE_NOOP("ProgramChanges", "Это уже есть в вашей версии программы."),
    "base_unreadable": QT_TRANSLATE_NOOP("ProgramChanges", "Не удалось прочитать файл программы."),
    "base_changed": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Файлы вашей программы отличаются от тех, для которых сделано изменение. "
                          "Если программа обновилась, отправьте запрос ещё раз из неё."),
    "modules_already_loaded": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Нужная часть программы загрузилась раньше изменения, и оно не применилось."),
    "change_does_not_compile": QT_TRANSLATE_NOOP("ProgramChanges", "В коде изменения ошибка, он не запускается."),
    # Outside the change core: this computer and the site.
    "storage_failed": _NO_ACCESS,
    "unexpected": QT_TRANSLATE_NOOP("ProgramChanges", "Не удалось выполнить действие. Подробности в журнале программы."),
    "change_not_offered": QT_TRANSLATE_NOOP("ProgramChanges", "Разработчик больше не предлагает это изменение."),
    "operation_in_progress": QT_TRANSLATE_NOOP(
        "ProgramChanges", "Предыдущее действие с этим запросом ещё не закончилось. Повторите через несколько секунд."),
}
_NOT_LOADED = QT_TRANSLATE_NOOP("ProgramChanges", "Не удалось получить изменение. Проверьте связь и повторите.")
_FILE_IN_DETAIL = frozenset({
    "path_invalid", "path_outside_program", "path_protected", "path_worker_entry", "extension_path_invalid",
    "base_unreadable", "base_changed", "modules_already_loaded", "change_does_not_compile"})


def _tr(text: str) -> str:
    return QCoreApplication.translate("ProgramChanges", text)


def refusal_text(code: str, detail: str = "") -> str:
    """One explanation in plain words. A place in the program is added when it helps the developer."""
    text = _tr(REFUSALS.get(code, _NOT_LOADED))
    if detail and code in _FILE_IN_DETAIL:
        return "\n".join((text, QCoreApplication.translate("ProgramChanges", "Место: {place}").format(place=detail)))
    if code == "change_overlaps" and detail.isdecimal():
        return " ".join((text, QCoreApplication.translate(
            "ProgramChanges", "Оно пришло по запросу № {number}.").format(number=detail)))
    return text


def state_text(item: ReceivedChange, *, switched_off: bool = False) -> str:
    """What the change does now and what the next start will bring."""
    record, translate = item.record, QCoreApplication.translate
    if record.off_reason == OFF_WITHDRAWN:
        return (translate("ProgramChanges", "Отозвано разработчиком. Перестанет действовать после перезапуска.")
                if item.running else translate("ProgramChanges", "Отозвано разработчиком."))
    if item.problem and item.problem[0] == "change_already_included":
        return translate("ProgramChanges", "Уже есть в вашей версии программы.")
    if record.enabled:
        if item.outgrown:
            return translate("ProgramChanges", "Больше не применяется: вошло в версию {version}.").format(
                version=item.shipped_in)
        if item.problem and item.problem[0] == "base_changed":
            return " ".join((translate("ProgramChanges", "На паузе."), refusal_text(*item.problem)))
        reason = item.problem or item.refused
        if reason:
            return " ".join((translate("ProgramChanges", "Не действует."), refusal_text(*reason)))
        if item.running:
            return translate("ProgramChanges", "Включено и действует.")
        if switched_off:
            return translate("ProgramChanges", "Включено, но программа сейчас запущена без изменений.")
        return translate("ProgramChanges", "Включено. Заработает после перезапуска.")
    state = (translate("ProgramChanges", "Выключено. Перестанет действовать после перезапуска.") if item.running
             else _tr(_OFF_STATES.get(record.off_reason, _NOT_YET)))
    return " ".join((state, refusal_text(*item.problem))) if item.problem else state


_NOT_YET = QT_TRANSLATE_NOOP("ProgramChanges", "Получено, ещё не включалось.")
_OFF_STATES = {
    OFF_PERSON: QT_TRANSLATE_NOOP("ProgramChanges", "Выключено."),
    OFF_REPLACED: QT_TRANSLATE_NOOP("ProgramChanges", "Заменено другим изменением."),
    OFF_START_FAILED: QT_TRANSLATE_NOOP("ProgramChanges", "Выключено: программа с ним не запустилась."),
}


def start_notices(received: tuple[ReceivedChange, ...], turned_off: tuple[str, ...]) -> tuple[str, ...]:
    """What this start did without the person. Gone as soon as the person has decided."""
    result, translate = [], QCoreApplication.translate
    for item in received:
        record = item.record
        if record.id in turned_off and record.off_reason == OFF_START_FAILED:
            result.append(translate("ProgramChanges", "Изменение «{title}» выключено: программа с ним не запустилась.")
                          .format(title=record.title))
        elif (record.enabled and item.refused and item.refused[0] != "change_already_included"
              and not item.outgrown):
            result.append(" ".join((
                translate("ProgramChanges", "Изменение «{title}» не действует.").format(title=record.title),
                refusal_text(item.refused[0]))))
    return tuple(result)


def content_lines(change: ProgramChange) -> tuple[str, ...]:
    translate, added = QCoreApplication.translate, sum(item.base_sha256 is None for item in change.modules)
    replaced, lines = len(change.modules) - added, []
    if replaced:
        lines.append(translate("ProgramChanges", "Меняет файлов программы: {count}").format(count=replaced))
    if added:
        lines.append(translate("ProgramChanges", "Добавляет файлов программы: {count}").format(count=added))
    if change.view:
        lines.append(translate("ProgramChanges", "Меняет вид окон, правок: {count}").format(count=len(change.view)))
    if change.extension is not None:
        lines.append(translate("ProgramChanges", "Добавляет личное расширение «{name}», файлов: {count}").format(
            name=change.extension.id, count=len(change.extension.files)))
    return tuple(lines)


def view_lines(change: ProgramChange) -> tuple[str, ...]:
    """Every change of a window in words; nothing of it is hidden behind a number."""
    translate = QCoreApplication.translate
    words = {
        "hide": translate("ProgramChanges", "Скрыть {place}"),
        "rename": translate("ProgramChanges", "Назвать «{value}»: {place}"),
        "min_width": translate("ProgramChanges", "Сделать не уже {value} точек: {place}"),
    }
    return tuple(words[item["operation"]].format(place=f'{item["window"]} / {item["path"]}', value=item["value"])
                 for item in change.view)
