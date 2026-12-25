"""Recorded native Code reply and bounded, immutable Explorer project closure."""
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZIP_DEFLATED

from utils.app_paths import get_resource_file
from .explorer_items_checkpoint import _bytes, _path
from .explorer_items_evidence import freeze_linear_code_project
from .explorer_items_program import freeze_candidate

FORMAT = "screph.recorded-explorer-demo.v1"
MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 256


def capture_code_reply(observation):
    """Read after the current workflow owner has resolved the exact candidate."""
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from ide_interaction.codegen.native_result_evidence import sanitize_native_execution_evidence

    store = ControlStore()
    delivery_id = observation["delivery_id"]
    snapshot = store.delivery_snapshot(delivery_id)
    latest = snapshot["results"][-1]
    result = json.loads(latest["result_json"])
    native = sanitize_native_execution_evidence(result.get("native_execution"))
    if (snapshot["observed_state"] != "terminal" or latest["completion_status"] != "completed"
            or result.get("success") is not True or native != observation.get("native_execution")
            or result.get("request_id") != native.get("request_id")):
        raise ValueError("Recorded Code reply differs from its completed native observation")
    prompt = store.task_for_delivery(delivery_id).objective
    answer = result.get("assistant_text") or result.get("result")
    if any(not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 64_000
           for text in (prompt, answer)):
        raise ValueError("Completed native Code result has no bounded model reply")
    return {"prompt": prompt, "answer": answer,
        "prompt_sha256": sha256(prompt.encode("utf-8")).hexdigest(),
        "answer_sha256": sha256(answer.encode("utf-8")).hexdigest(),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "origin_receipt": {**native, "delivery_id": delivery_id}}


def _validate_reply(reply, native):
    if not isinstance(reply, dict) or reply.get("origin_receipt") != native:
        raise ValueError("Recorded reply has another native Code origin")
    if not all(native.get(key) for key in ("backend", "model", "request_id", "thread_id", "turn_id", "delivery_id")):
        raise ValueError("Recorded reply has no native Code identity")
    for key in ("prompt", "answer"):
        value = reply.get(key)
        if (not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 64_000
                or sha256(value.encode("utf-8")).hexdigest() != reply.get(key + "_sha256")):
            raise ValueError("Recorded Code reply text changed")


def publish(report_path, output):
    """Publish only artifacts qualified by all three actual Runtime cases."""
    from .explorer_demo_checkpoint import prepare_demo_checkpoint
    report_path, output = _path(report_path), _path(output)
    report_data = _bytes(report_path)
    report = json.loads(report_data)
    if report.get("results", [{}])[0].get("status") != "passed":
        raise ValueError("Recorded Explorer presentation requires a passed native preparation")
    checkpoint = prepare_demo_checkpoint(report_path, output / "verified-native-source")
    evidence = report["results"][0]["evidence"]
    reply = evidence.get("recorded_code_reply")
    native = {**checkpoint["evidence"]["code_native_execution"],
              "delivery_id": (reply or {}).get("origin_receipt", {}).get("delivery_id")}
    _validate_reply(reply, native)
    root = Path(checkpoint["project_path"]).parent
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        files["project/" + path.relative_to(root).as_posix()] = _bytes(path)
    files["code/program.py"] = _bytes(checkpoint["candidate"]["path"])
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_BYTES:
        raise ValueError("Recorded Explorer project exceeds its artifact budget")
    frozen = checkpoint["frozen"]
    document = {"format": FORMAT, "reply": reply,
        "project_file": "project/" + Path(checkpoint["project_path"]).name,
        "program_file": "code/program.py",
        "project_identity": {key: frozen[key] for key in ("project_sha256", "project_id", "bindings", "code_blocks")},
        "program_sha256": checkpoint["candidate"]["sha256"],
        "files": {name: {"size": len(data), "sha256": sha256(data).hexdigest()} for name, data in files.items()},
        "qualification": {"process_exit_code": 0, "shutdown_status": "passed", "runtime_cases": ["runtime", "resize", "scroll"]},
        "source": {"run_id": report["run_id"], "report_sha256": sha256(report_data).hexdigest(),
                   "old_receipt_reusable_as_live_authority": False}}
    target = output / "explorer-agent.zip"
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("recording.json", json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"))
        for name, data in files.items():
            archive.writestr(name, data)
    manifest = {"format": FORMAT, "file": target.name, "size_bytes": target.stat().st_size,
                "sha256": sha256(target.read_bytes()).hexdigest()}
    target.with_name("explorer-agent-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def materialize(output, configured=""):
    """No source report, former Handoff authority, connection, or model call."""
    target = (Path(configured).expanduser().resolve(strict=True) if configured else
              get_resource_file("application_test_lab", "fixtures", "recorded_agent", "explorer-agent.zip"))
    if target.stat().st_size > MAX_BYTES:
        raise ValueError("Recorded Explorer archive is too large")
    data = target.read_bytes()
    manifest = json.loads(target.with_name(target.stem + "-manifest.json").read_text("utf-8"))
    if manifest != {"format": FORMAT, "file": target.name, "size_bytes": len(data), "sha256": sha256(data).hexdigest()}:
        raise ValueError("Recorded Explorer archive differs from its manifest")
    output = _path(output)
    if output.exists():
        raise ValueError("Recorded Explorer project requires a new workspace")
    with ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if (len(infos) > MAX_FILES + 1 or len(set(names)) != len(names)
                or sum(info.file_size for info in infos) > MAX_BYTES
                or any(info.file_size > 16 * 1024 * 1024 or info.is_dir() or info.flag_bits & 1
                       or PurePosixPath(info.filename).is_absolute() or ":" in info.filename
                       or "\\" in info.filename or ".." in PurePosixPath(info.filename).parts for info in infos)):
            raise ValueError("Recorded Explorer archive has an unsafe inventory")
        meta = archive.getinfo("recording.json")
        if meta.file_size > 512_000:
            raise ValueError("Recorded Explorer metadata exceeds its budget")
        document = json.loads(archive.read(meta))
        if (document.get("format") != FORMAT
                or document.get("qualification") != {"process_exit_code": 0, "shutdown_status": "passed", "runtime_cases": ["runtime", "resize", "scroll"]}
                or document.get("source", {}).get("old_receipt_reusable_as_live_authority") is not False
                or set(names) != {"recording.json", *document["files"]}
                or not all(document.get(key) in document["files"] for key in ("project_file", "program_file"))):
            raise ValueError("Recorded Explorer presentation is not qualified")
        reply = document["reply"]
        _validate_reply(reply, reply["origin_receipt"])
        payloads = {}
        for name, identity in document["files"].items():
            payload = archive.read(name)
            if identity != {"size": len(payload), "sha256": sha256(payload).hexdigest()}:
                raise ValueError("Recorded Explorer artifact changed: " + name)
            payloads[name] = payload
    output.mkdir(parents=True, exist_ok=False)
    for name, payload in payloads.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    project = output / document["project_file"]
    frozen = freeze_linear_code_project(str(project), output)
    if {key: frozen[key] for key in document["project_identity"]} != document["project_identity"]:
        raise ValueError("Recorded Explorer project identity changed")
    program = output / document["program_file"]
    candidate = freeze_candidate({"path": str(program), "workspace": str(program.parent),
                                  "sha256": document["program_sha256"]}, output / "frozen-code")
    return {"frozen": frozen, "candidate": candidate, "project_path": str(project), "reply": reply,
        "evidence": {"recording_sha256": manifest["sha256"], "model_called_on_replay": False,
                     "old_receipt_reusable_as_live_authority": False, "code_native_execution": reply["origin_receipt"]}}
