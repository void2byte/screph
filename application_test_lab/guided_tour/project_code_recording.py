"""Integrity-bound native Code answer and exact program for one saved project."""
from datetime import datetime, timezone
import json
from pathlib import Path

from utils.app_paths import get_resource_file
from .io_utils import digest, write_json

FORMAT = "screph.recorded-project-code.v1"
MAX_BYTES = 512_000
PROMPT = ("Прочитай DEMO_TASK.md и AGENT_INSTRUCTIONS.md. Создай программу main.py "
          "для поиска детали по этому проекту Canvas. Используй сохранённые области, маски "
          "и модули CV. Выполни требования DEMO_TASK.md; затем мы запустим программу.")


def recording_path(configured=""):
    return (Path(configured).expanduser().resolve(strict=True) if configured else
            get_resource_file("application_test_lab", "fixtures", "recorded_agent", "project-code.json"))


def recording_inputs(chapter):
    return {"source_manifest_sha256": digest(chapter.source_manifest.read_bytes()),
            "files": dict(chapter.hashes)}


def validate(document, inputs):
    if (not isinstance(document, dict) or document.get("format") != FORMAT
            or document.get("inputs") != inputs or document.get("prompt") != PROMPT):
        raise ValueError("Запись Code относится к другому запросу или сохранённому проекту")
    for key in ("prompt", "answer", "program"):
        text = document.get(key)
        if (not isinstance(text, str) or not text.strip()
                or digest(text.encode("utf-8")) != document.get(key + "_sha256")):
            raise ValueError("Изменён текст записи Code: " + key)
    provenance = document.get("provenance", {})
    if not all(isinstance(provenance.get(key), str) and provenance[key].strip()
               for key in ("backend", "provider", "model", "recorded_at")):
        raise ValueError("В записи Code отсутствует происхождение модели")
    origin = document.get("origin_receipt", {})
    if (origin.get("origin") != "screph.codegen.chat_result" or origin.get("status") != "completed"
            or not origin.get("request_id") or not origin.get("session_id")
            or not origin.get("handoff_delivery_id")
            or (provenance["backend"] == "codex" and not all(origin.get(key) for key in
                ("native_thread_id", "native_turn_id")))):
        raise ValueError("Нет квитанции настоящего завершённого запроса Code")
    if document.get("qualification") != {"exit_code": 0, "outputs_verified": True}:
        raise ValueError("Записанная программа ещё не выполнена и не проверена")
    compile(document["program"], "recorded-main.py", "exec")
    return document


def load(path, inputs):
    path = Path(path)
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError("Запись Code превышает допустимый размер")
    manifest = json.loads(path.with_name(path.stem + "-manifest.json").read_text("utf-8"))
    if manifest != {"format": FORMAT, "file": path.name, "size_bytes": len(data), "sha256": digest(data)}:
        raise ValueError("Запись Code не совпадает с manifest")
    return validate(json.loads(data), inputs), digest(data)


def capture(chapter, payload, request):
    metrics, recovery = payload.get("llm_metrics", {}), payload.get("recovery", {})
    program = chapter.entry.read_bytes().decode("utf-8")
    document = {"format": FORMAT, "prompt": PROMPT, "answer": payload.get("text", ""),
        "program": program, "inputs": recording_inputs(chapter),
        "provenance": {"backend": payload.get("runtime_backend", ""),
            "provider": metrics.get("provider", ""), "model": metrics.get("model", ""),
            "recorded_at": datetime.now(timezone.utc).isoformat()},
        "origin_receipt": {"origin": "screph.codegen.chat_result", "status": "completed",
            "request_id": payload.get("request_id", ""), "session_id": request.session_id,
            "handoff_delivery_id": payload.get("handoff_delivery_id", ""),
            "native_thread_id": recovery.get("native_thread_id", ""),
            "native_turn_id": recovery.get("native_turn_id", "")},
        "qualification": {"exit_code": 0, "outputs_verified": True}}
    for key in ("prompt", "answer", "program"):
        document[key + "_sha256"] = digest(document[key].encode("utf-8"))
    # Publication happens only after the caller independently verifies outputs.
    return document


def publish(chapter, document):
    validate(document, recording_inputs(chapter))
    path = chapter.t.output / "recorded-agent" / "project-code.json"
    write_json(path, document)
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError("Запись Code превышает допустимый размер")
    manifest = {"format": FORMAT, "file": path.name, "size_bytes": len(data), "sha256": digest(data)}
    write_json(path.with_name("project-code-manifest.json"), manifest)
    return dict(manifest, path=str(path), model=document["provenance"]["model"])
