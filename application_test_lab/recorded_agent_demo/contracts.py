"""Small, integrity-bound demo publications; no Agent history or authority."""
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path

from utils.app_paths import get_resource_file

FORMAT = "screph.recorded-agent-demo.v1"
MANIFEST_FORMAT = "screph.recorded-agent-demo-manifest.v1"
ORIGIN = "screph.agent-chat-result"
RECORDING_IDS = frozenset({"coins", "color", "document", "learning", "code",
                           "film-parts-cv", "film-parts-code", "film-banana-people"})
MAX_BYTES = 512_000
MAX_TEXT = 48_000


def digest_text(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _text(value, label, *, maximum=MAX_TEXT):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(ord(char) < 32 and char not in "\n\r\t" for char in value)):
        raise ValueError("Недопустимое поле записи агента: " + label)
    return value


def _hash(value):
    if (not isinstance(value, str) or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)):
        raise ValueError("Недопустимый SHA-256 записи агента")
    return value


def _json(path):
    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError("Запись агента превышает допустимый размер")
    return json.loads(data), data


def default_root():
    return get_resource_file("application_test_lab", "fixtures", "recorded_agent")


def recording_entry(recording_id, *, root=None):
    if recording_id not in RECORDING_IDS:
        raise ValueError("Неизвестная запись агента")
    root = Path(root) if root is not None else default_root()
    document, _ = _json(root / "manifest.json")
    if document.get("format") != MANIFEST_FORMAT or not isinstance(document.get("recordings"), dict):
        raise ValueError("Неизвестный manifest записей агента")
    entry = document["recordings"].get(recording_id)
    if not isinstance(entry, dict):
        raise ValueError("Запись агента ещё не подготовлена: " + recording_id)
    _text(entry.get("prompt"), "prompt")
    if digest_text(entry["prompt"]) != _hash(entry.get("prompt_sha256")):
        raise ValueError("Запрос агента изменён после подготовки manifest")
    validate_inputs(entry.get("inputs"))
    return root, entry


def validate_inputs(inputs):
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 8:
        raise ValueError("Запись должна указывать собственные входные материалы")
    for row in inputs:
        if not isinstance(row, dict) or set(row) != {"file", "sha256", "size_bytes", "kind"}:
            raise ValueError("Недопустимый входной материал записи")
        filename = _text(row.get("file"), "input file", maximum=512)
        path = Path(filename)
        if path.is_absolute() or ".." in path.parts or ":" in filename or "\\" in filename:
            raise ValueError("Материал должен быть относительным файлом каталога fixtures")
        _hash(row.get("sha256"))
        if type(row.get("size_bytes")) is not int or not 1 <= row["size_bytes"] <= 50_000_000:
            raise ValueError("Недопустимый размер материала записи")
        if row.get("kind") not in {"image", "cv_context"}:
            raise ValueError("Неизвестный тип материала записи")
    return inputs


@dataclass(frozen=True)
class RecordedAgentReply:
    recording_id: str
    prompt: str
    answer: str
    provenance: dict
    inputs: tuple
    receipt: dict
    sha256: str

    def evidence(self):
        return {"recording_id": self.recording_id, "mode": "recorded", "offline": True,
                "model_requests": 0, "sha256": self.sha256,
                "prompt_sha256": digest_text(self.prompt), "answer_sha256": digest_text(self.answer),
                "provenance": dict(self.provenance), "inputs": list(self.inputs),
                "origin_receipt": dict(self.receipt)}


def validate_recording(document, *, recording_id, entry):
    validate_reply_projection(document, recording_id=recording_id, entry=entry, expected_format=FORMAT)
    if document["origin_receipt"]["status"] != "completed":
        raise ValueError("Нет квитанции завершённого настоящего запроса агента")
    return document


def validate_reply_projection(document, *, recording_id, entry, expected_format):
    """Shared text/integrity checks; completion belongs to each archive contract."""
    if recording_id not in RECORDING_IDS:
        raise ValueError("Неизвестная запись агента")
    if (not isinstance(document, dict) or set(document) != {
            "format", "recording_id", "prompt", "answer", "prompt_sha256", "answer_sha256",
            "inputs", "provenance", "origin_receipt"} or document.get("format") != expected_format
            or document.get("recording_id") != recording_id):
        raise ValueError("Неизвестный формат записи агента")
    for key in ("prompt", "answer"):
        _text(document.get(key), key)
        if digest_text(document[key]) != _hash(document.get(key + "_sha256")):
            raise ValueError("Текст записи агента не совпадает с SHA-256")
    if document["prompt"] != entry["prompt"] or document["inputs"] != entry["inputs"]:
        raise ValueError("Запись не относится к текущему запросу и входным материалам")
    validate_inputs(document["inputs"])
    provenance = document["provenance"]
    if not isinstance(provenance, dict) or set(provenance) != {"backend", "provider", "model", "recorded_at", "usage"}:
        raise ValueError("Недопустимое происхождение ответа агента")
    if provenance["backend"] not in {"codex", "custom"}:
        raise ValueError("Неподдерживаемый исполнитель записи агента")
    for key in ("provider", "model", "recorded_at"):
        _text(provenance.get(key), key, maximum=256)
    usage = provenance["usage"]
    if not isinstance(usage, dict) or set(usage) - {"prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens", "usage_complete", "cost_usd", "source", "scope"}:
        raise ValueError("Недопустимые сведения о расходе записи")
    for key, value in usage.items():
        if value is None:
            continue
        if key == "usage_complete":
            valid = type(value) is bool
        elif key in {"source", "scope"}:
            valid = isinstance(value, str) and len(value) <= 256
        elif key == "cost_usd":
            valid = (value == "" or (type(value) in {int, float}
                                      and math.isfinite(value) and value >= 0))
        else:
            valid = type(value) is int and value >= 0
        if not valid:
            raise ValueError("Недопустимое значение расхода записи")
    receipt = document["origin_receipt"]
    if (not isinstance(receipt, dict) or set(receipt) != {
            "origin", "status", "request_id", "session_id", "native_thread_id", "native_turn_id",
            "prompt_sha256", "answer_sha256"} or receipt.get("origin") != ORIGIN):
        raise ValueError("Нет квитанции настоящего запроса агента")
    _text(receipt.get("status"), "status", maximum=256)
    for key in ("request_id", "session_id"):
        _text(receipt.get(key), key, maximum=256)
    for key in ("prompt_sha256", "answer_sha256"):
        if receipt.get(key) != document[key]:
            raise ValueError("Квитанция относится к другой редакции ответа")
    for key in ("native_thread_id", "native_turn_id"):
        if not isinstance(receipt.get(key), str) or len(receipt[key]) > 256:
            raise ValueError("Недопустимая native identity записи")
        if provenance["backend"] == "codex":
            _text(receipt[key], key, maximum=256)
    return document


def load_recording(recording_id, *, root=None):
    root, entry = recording_entry(recording_id, root=root)
    if entry.get("status") != "recorded":
        raise ValueError("Настоящий ответ агента ещё не записан: " + recording_id)
    filename = entry.get("file")
    if not isinstance(filename, str) or Path(filename).name != filename or Path(filename).suffix != ".json":
        raise ValueError("Запись должна быть локальным JSON manifest")
    document, data = _json(root / filename)
    actual_hash = sha256(data).hexdigest()
    if actual_hash != _hash(entry.get("sha256")) or len(data) != entry.get("size_bytes"):
        raise ValueError("Файл записи агента не совпадает с integrity manifest")
    validate_recording(document, recording_id=recording_id, entry=entry)
    return RecordedAgentReply(recording_id, document["prompt"], document["answer"],
                              document["provenance"], tuple(document["inputs"]),
                              document["origin_receipt"], actual_hash)
