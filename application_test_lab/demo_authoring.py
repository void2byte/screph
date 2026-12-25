"""Verifiable authoring edits; a saved RunPlan contains an independent snapshot."""
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile

from screph_character.speech_score import combine_scores, parse_score

from .demo_script_catalog import scene_cards

SCRIPT_FORMAT = "screph.demo-script.v2"
MAX_SCRIPT_BYTES = 256_000
FOCUS_TARGETS = ("creation_intent", "structure_tabs", "processing_scope", "explicit_run",
                 "voice_annotation", "voice_task")
TIMING_FIELDS = ("pointer_move", "before_click", "click_hold", "feedback", "drag", "scroll")


def empty_script(scenario_id):
    scene_cards(scenario_id)
    return {"format": SCRIPT_FORMAT, "scenario_id": scenario_id, "scenes": {}}


def default_scene(card):
    commands = [{"kind": "narration"}, {"kind": "action"}]
    if card.narration_after_action:
        commands.reverse()
    return {"source_hash": card.source_hash, "title": card.title,
            "visual_text": card.visual_text, "speech_text": card.speech_text,
            "result_text": card.result_text, "result_speech": card.result_speech,
            "minimum_seconds": 0.0, "timing": {}, "agent_notes": "", "commands": commands, "gestures": []}


def merge_script_documents(base, local, incoming):
    """Merge independent author fields; reject competing changes without loss."""
    base, local, incoming = (validate_script(value) for value in (base, local, incoming))
    identity = base["scenario_id"]
    if any(value["scenario_id"] != identity for value in (local, incoming)):
        raise ValueError("Правки относятся к разным демонстрациям")
    result = empty_script(identity)
    for card in scene_cards(identity):
        original, current, remote = (value["scenes"].get(card.key, default_scene(card))
                                     for value in (base, local, incoming))
        merged = {}
        for field, value in original.items():
            mine, theirs = current[field], remote[field]
            if field == "gestures" and mine != value and theirs != value and mine != theirs:
                old, own, other = ({item["id"]: item for item in values} for values in (value, mine, theirs))
                combined = []
                for identity in dict.fromkeys([*own, *other, *old]):
                    previous, ours, incoming_item = old.get(identity), own.get(identity), other.get(identity)
                    if ours != previous and incoming_item != previous and ours != incoming_item:
                        raise ValueError(f"Сцена «{card.title}»: один жест изменён одновременно в двух окнах")
                    selected = ours if incoming_item == previous else incoming_item
                    if selected is not None:
                        combined.append(deepcopy(selected))
                merged[field] = combined
                continue
            if mine != value and theirs != value and mine != theirs:
                raise ValueError(f"Сцена «{card.title}», поле {field}: правки одновременно изменены в двух окнах")
            merged[field] = deepcopy(mine if theirs == value else theirs)
        result["scenes"][card.key] = merged
    return validate_script(result)


def _text(value, name, *, nonempty=False):
    if (not isinstance(value, str) or len(value) > 16_000
            or any(ord(char) < 32 and char not in "\n\r\t" for char in value)
            or (nonempty and not value.strip())):
        raise ValueError(f"Недопустимый текст: {name}")
    return value


def _seconds(value, name, *, maximum=300, positive=False):
    if (type(value) not in (float, int) or not math.isfinite(value)
            or not 0 <= value <= maximum or (positive and value == 0)):
        raise ValueError(f"Недопустимая длительность: {name}")
    return float(value)


def _commands(value):
    fields = {"action": {"kind"}, "narration": {"kind"}, "pause": {"kind", "seconds"},
              "caption": {"kind", "text", "speech_text", "seconds"}, "focus": {"kind", "target"}}
    if not isinstance(value, list) or not 2 <= len(value) <= 64:
        raise ValueError("Сцена должна содержать от 2 до 64 команд")
    result = []
    for command in value:
        if (not isinstance(command, dict) or not isinstance(command.get("kind"), str)
                or command["kind"] not in fields):
            raise ValueError("Неизвестная команда демонстрации")
        kind = command["kind"]
        if set(command) != fields[kind]:
            raise ValueError(f"Недопустимые поля команды: {kind}")
        checked = dict(command)
        if "seconds" in command:
            checked["seconds"] = _seconds(command["seconds"], kind)
        if kind == "caption":
            for name in ("text", "speech_text"):
                _text(command[name], name, nonempty=True)
        if kind == "focus" and command["target"] not in FOCUS_TARGETS:
            raise ValueError("Неизвестный контрол для подсветки")
        result.append(checked)
    for kind in ("action", "narration"):
        if sum(command["kind"] == kind for command in result) != 1:
            raise ValueError("Сцена должна содержать ровно одно исходное действие и одну реплику")
    if sum(command.get("seconds", 0) for command in result) > 600:
        raise ValueError("Сумма добавленных пауз сцены превышает 600 секунд")
    return result


def validate_script(document, *, require_current=True):
    if (not isinstance(document, dict) or set(document) != {"format", "scenario_id", "scenes"}
            or document["format"] != SCRIPT_FORMAT or not isinstance(document["scenario_id"], str)):
        raise ValueError("Неизвестный формат редактора демонстраций")
    cards = {card.key: card for card in scene_cards(document["scenario_id"])}
    edits = document["scenes"]
    if (not isinstance(edits, dict) or len(edits) > 256
            or any(not isinstance(key, str) or not key or len(key) > 128 for key in edits)
            or (require_current and set(edits) - set(cards))):
        raise ValueError("В документе есть неизвестные или удалённые сцены")
    result = empty_script(document["scenario_id"])
    for key, edit in edits.items():
        card = cards.get(key)
        base = default_scene(card or cards["introduction"])
        if not isinstance(edit, dict) or set(edit) != set(base):
            raise ValueError(f"Недопустимые поля сцены: {key}")
        if (not isinstance(edit["source_hash"], str) or len(edit["source_hash"]) != 64
                or any(char not in "0123456789abcdef" for char in edit["source_hash"])):
            raise ValueError(f"Недопустимая версия исходника: {key}")
        if require_current and edit["source_hash"] != card.source_hash:
            raise ValueError(f"Исходная сцена изменена; сверить и сохранить правки: {key}")
        normalized = dict(edit)
        for name in ("title", "visual_text", "speech_text", "result_text", "result_speech", "agent_notes"):
            _text(edit[name], name, nonempty=name in {"title", "speech_text"})
        if require_current and ((edit["result_speech"].strip() and not edit["result_text"].strip())
                or (edit["result_text"] != card.result_text and edit["result_text"].strip()
                    and not edit["result_speech"].strip())):
            raise ValueError("Текст результата и его речевая версия должны быть заполнены вместе")
        if require_current and not card.result_text and (edit["result_text"] or edit["result_speech"]):
            raise ValueError("В этой сцене нет отдельной реплики результата; добавьте команду пояснения")
        normalized["minimum_seconds"] = _seconds(edit["minimum_seconds"], key)
        timing = edit["timing"]
        if not isinstance(timing, dict) or set(timing) - set(TIMING_FIELDS):
            raise ValueError("Неизвестная длительность действия")
        normalized["timing"] = {name: _seconds(value, name, maximum=30,
                                              positive=name in {"pointer_move", "drag", "scroll"})
                                for name, value in timing.items()}
        normalized["commands"] = _commands(edit["commands"])
        combine_scores(edit["speech_text"], edit["result_speech"],
                       *(command["speech_text"] for command in normalized["commands"]
                         if command["kind"] == "caption"))
        from .demo_choreography import validate_gestures
        normalized["gestures"] = validate_gestures(edit["gestures"])
        if require_current and not card.commands_supported and (normalized["commands"] != base["commands"]
                                             or timing or normalized["minimum_seconds"]):
            raise ValueError(f"Этой вложенной репликой управляет её окно: {key}")
        result["scenes"][key] = normalized
    try:
        size = max(len(json.dumps(result, ensure_ascii=True, allow_nan=False).encode()),
                   len(_saved_json(result).encode("utf-8")))
    except (ValueError, TypeError) as error:
        raise ValueError("Недопустимые данные демонстрации") from error
    if size > MAX_SCRIPT_BYTES:
        raise ValueError("Документ демонстрации превышает 256 КБ")
    return result


def _saved_json(document):
    return json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def builtin_script(scenario_id):
    """Read the finite bundled authorial script, retaining raw inline cues."""
    if scenario_id != "demo.program-overview":
        return None
    from utils.app_paths import get_resource_file
    path = get_resource_file("screph_character", "scripts", "demo.program-overview.json")
    if not path.is_file():
        raise ValueError("Встроенный сценарий demo.program-overview отсутствует")
    if path.is_symlink() or path.stat().st_size > MAX_SCRIPT_BYTES:
        raise ValueError("Недопустимый встроенный сценарий demo.program-overview")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("scenario_id") != scenario_id:
        raise ValueError("Встроенный сценарий относится к другой демонстрации")
    return validate_script(document, require_current=False)


def validated_parameter(raw, scenario_id):
    if not isinstance(raw, str) or len(raw.encode()) > MAX_SCRIPT_BYTES:
        raise ValueError("Недопустимый параметр demo_script")
    if not raw:
        document = builtin_script(scenario_id)
        return validate_script(document) if document is not None else empty_script(scenario_id)
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("Некорректный JSON редактора демонстраций") from error
    if not isinstance(document, dict) or document.get("scenario_id") != scenario_id:
        raise ValueError("Правки относятся к другой демонстрации")
    return validate_script(document)


def scene_edit(execution, scene_key):
    raw = execution.parameters.get("demo_script", "")
    cache_key = (execution.scenario_id, raw)
    cached = getattr(execution, "_demo_script_document", None)
    if cached is None or getattr(execution, "_demo_script_cache_key", None) != cache_key:
        cached = validated_parameter(raw, execution.scenario_id)
        execution._demo_script_document = cached
        execution._demo_script_cache_key = cache_key
    return deepcopy(cached["scenes"].get(scene_key))


def rendered_scene(execution, scene_key, defaults=None):
    edit = scene_edit(execution, scene_key)
    if edit is not None:
        return edit
    if defaults is not None:
        return deepcopy(defaults)
    card = next((card for card in scene_cards(execution.scenario_id) if card.key == scene_key), None)
    if card is None:
        raise ValueError(f"Неизвестная сцена: {scene_key}")
    return default_scene(card)


def presentation_allowance(scenario_id, parameters, base_seconds):
    """Budget authored presentation separately from operation watchdogs."""
    raw = parameters.get("demo_script", "")
    if not raw:
        return 0.0
    from ui_common.demo_timing import DemoTiming
    document = validated_parameter(raw, scenario_id)
    cards = {card.key: card for card in scene_cards(scenario_id)}
    baseline = DemoTiming.from_parameters(parameters)
    seconds, factor = 0.0, 1.0
    for key, edit in document["scenes"].items():
        seconds += edit["minimum_seconds"]
        gestures = edit["gestures"]
        seconds += max((gesture["at_seconds"] for gesture in gestures), default=0.)
        seconds += sum(gesture["seconds"] * (2 if gesture["kind"] == "zoom" else 1)
                       + gesture.get("hold_seconds", 0.) + (1.6 if gesture["kind"] == "zoom" else 0.)
                       for gesture in gestures)
        for command in edit["commands"]:
            seconds += command.get("seconds", 0)
            if command["kind"] == "caption" and parameters.get("narration_enabled"):
                seconds += 240  # Existing per-clip narration watchdog.
        if parameters.get("narration_enabled"):
            seconds += 240 * sum(parse_score(edit[name]).speech_text !=
                                 parse_score(getattr(cards[key], name)).speech_text
                                 for name in ("speech_text", "result_speech"))
        for name, value in edit["timing"].items():
            factor = max(factor, value / getattr(baseline, name))
    return seconds + base_seconds * (factor - 1)


class ScriptStore:
    """Local authoring documents; the player does not read mutable files."""
    def __init__(self, root=None, *, use_builtin=None):
        self.use_builtin = root is None if use_builtin is None else use_builtin
        if root is None:
            from utils.app_paths import get_runtime_data_dir
            root = get_runtime_data_dir() / "demonstration-scripts"
        self.root = Path(root)

    def path_for(self, scenario_id):
        scene_cards(scenario_id)  # Only finite IDs; not a path from the user.
        return self.root / (scenario_id + ".json")

    def load(self, scenario_id):
        path = self.path_for(scenario_id)
        if not path.exists():
            if self.use_builtin:
                document = builtin_script(scenario_id)
                if document is not None:
                    return document
            return empty_script(scenario_id)
        if path.is_symlink() or path.stat().st_size > MAX_SCRIPT_BYTES:
            raise ValueError("Недопустимый файл редактора демонстраций")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("scenario_id") != scenario_id:
            raise ValueError("Файл относится к другой демонстрации")
        return validate_script(value, require_current=False)

    def save(self, document, *, require_current=True):
        value = validate_script(document, require_current=require_current)
        path = self.path_for(value["scenario_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            raise ValueError("Файл редактора не должен быть символической ссылкой")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(_saved_json(value))
                stream.flush()
            temporary.replace(path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()
        return path


def export_agent_brief(document):
    value = validate_script(document, require_current=False)
    cards = {card.key: card for card in scene_cards(value["scenario_id"])}
    lines = [f"# Правки демонстрации {value['scenario_id']}", "",
             "Заметки разработчика относятся к указанным сценам. Сверить текущий интерфейс, "
             "обновить обе версии текста и проверить реальное действие и результат.", ""]
    for key, edit in value["scenes"].items():
        source = cards[key].source if key in cards else "Сцена удалена из текущего каталога"
        lines.extend([f"## {key}: {edit['title']}", f"Источник: `{source}`", "",
                      f"Версия основы: `{edit['source_hash']}`", "",
                      "Экранный текст:", edit["visual_text"], "", "Речевая версия:", edit["speech_text"], "",
                      "Экранный текст результата:", edit["result_text"] or "—", "",
                      "Речевая версия результата:", edit["result_speech"] or "—", "",
                      "Заметка разработчика:", edit["agent_notes"] or "—", "",
                      "Команды: " + json.dumps(edit["commands"], ensure_ascii=False),
                      "Движения и зум: " + json.dumps(edit["gestures"], ensure_ascii=False),
                      f"Минимальная длительность: {edit['minimum_seconds']:g} с.",
                      "Длительности действий: " + json.dumps(edit["timing"], ensure_ascii=False), ""])
    return "\n".join(lines)
