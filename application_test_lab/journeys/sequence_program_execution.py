"""Bounded Lab execution of the exact immutable, owner-published CV program."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from screen_selector.cv.temporal.replay import PROGRAM_BYTES, read_temporal_replay_files
from .sequence_program_validation import validate_sequence_receipt

MAX_OUTPUT_BYTES = 1_000_000
MAX_RUN_SECONDS = 90


def _closure_hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {ref: sha256(raw).hexdigest() for ref, raw in sorted(files.items())}


def freeze_sequence_code_candidate(payload, candidate_path, workspace, output):
    """Bind newly authored bytes to Code's actual per-turn write journal."""
    from ide_interaction.codegen.gui.workers import _compact_workspace_changes
    from .explorer_items_program import freeze_candidate
    path = Path(candidate_path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError("Code did not publish a bounded standalone sequence program")
    changes = payload.get("workspace_changes")
    if not isinstance(changes, list):
        raise ValueError("Code candidate has no native write journal")
    compact = _compact_workspace_changes(changes)
    actual_sha, actual_size = "sha256:" + sha256(path.read_bytes()).hexdigest(), path.stat().st_size
    empty_sha = "sha256:" + sha256(b"").hexdigest()
    matching = [row for row in compact if row.get("change_status") == "applied"
                and row.get("before_exists") is False and row.get("after_exists") is True
                and Path(row.get("path") or "").resolve(strict=False) == path
                and row.get("before") == {"sha256_bytes": empty_sha, "size_bytes": 0}
                and row.get("after") == {"sha256_bytes": actual_sha, "size_bytes": actual_size}]
    if len(matching) != 1:
        raise ValueError("Code candidate differs from its exact native write journal")
    observed = matching[0]
    frozen = freeze_candidate({"path": str(path), "workspace": str(workspace),
        "sha256": observed["after"]["sha256_bytes"]}, Path(output))
    return {**frozen, "native_write": observed}


def inspect_sequence_program(manifest_path, *, expected_digest, expected_indices):
    """Verify the exact source closure before Code sees construction pixels."""
    files = read_temporal_replay_files(manifest_path, expected_digest=expected_digest)
    manifest = json.loads(files["manifest.json"])
    entries = manifest["input_snapshot"]["entries"]
    indices = [entry["timeline_placement"]["timeline_frame_index"] for entry in entries
               if entry.get("timeline_placement") is not None]
    if indices != list(expected_indices) or len(entries) != len(expected_indices):
        raise ValueError("Sequence program source closure differs from the approved interval")
    members = [member for asset in manifest["input_snapshot"]["source_catalog"]["assets"]
               for member in asset["members"]]
    if len(members) != len(entries):
        raise ValueError("Sequence program contains pixels outside its approved interval")
    return {"manifest": manifest, "closure_hashes": _closure_hashes(files),
            "source_indices": indices, "artifact_digest": expected_digest,
            "manifest_path": str(Path(manifest_path).resolve(strict=True))}


def require_same_sequence_recipe(construction, replay):
    """Compare executable material while preserving each source-bound receipt.

    Sequence authoring hashes the request/context, snapshot and authoring
    revision together with its executable fields. Expanding the source changes
    that authored digest; the replay embeds the actual executable fields too.
    """
    from screen_selector.capture.application.frozen_source_catalog import canonical_bytes
    from screen_selector.cv.temporal.replay import _validate_manifest
    # Reuse the owner contract before projecting anything: complete manifest,
    # recipe/config hashes, typed input/catalog and exact source binding.
    try:
        first, _ = _validate_manifest(construction["manifest"])
        second, _ = _validate_manifest(replay["manifest"])
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError("Sequence recipe comparison requires valid owner replay manifests") from error

    def executable(recipe):
        payload = {key: value for key, value in recipe.items()
                   if key not in {"recipe_id", "recipe_hash", "source"}}
        payload["execution"] = {key: value for key, value in recipe["execution"].items()
                                if key != "authored_recipe_digest"}
        return canonical_bytes(payload)

    executable_bytes = executable(first["recipe"])
    if (set(first["recipe"]) != set(second["recipe"])
            or set(first["recipe"]["execution"]) != set(second["recipe"]["execution"])
            or executable_bytes != executable(second["recipe"])):
        raise ValueError("Sequence evaluation changed the frozen executable recipe")

    def fixed(payload, changing):
        return canonical_bytes({key: value for key, value in payload.items() if key not in changing})

    if (fixed(first["recipe"]["source"], {"input_snapshot_id", "input_snapshot_hash", "frame_count", "source_catalog"})
            != fixed(second["recipe"]["source"], {"input_snapshot_id", "input_snapshot_hash", "frame_count", "source_catalog"})
            or fixed(first["input_snapshot"], {"snapshot_id", "entries", "source_catalog"})
            != fixed(second["input_snapshot"], {"snapshot_id", "entries", "source_catalog"})):
        raise ValueError("Sequence evaluation changed the frozen source binding")
    first_catalog, second_catalog = (item["input_snapshot"]["source_catalog"] for item in (first, second))
    if (fixed(first_catalog, {"input_snapshot_id", "catalog_sha256", "assets"})
            != fixed(second_catalog, {"input_snapshot_id", "catalog_sha256", "assets"})
            or canonical_bytes([json.loads(fixed(asset, {"members"})) for asset in first_catalog["assets"]])
            != canonical_bytes([json.loads(fixed(asset, {"members"})) for asset in second_catalog["assets"]])):
        raise ValueError("Sequence evaluation changed the frozen source catalog identity")
    first_entries, second_entries = first["input_snapshot"]["entries"], second["input_snapshot"]["entries"]
    if (len(second_entries) <= len(first_entries)
            or canonical_bytes(first_entries) != canonical_bytes(second_entries[:len(first_entries)])):
        raise ValueError("Sequence evaluation source is not the frozen construction prefix")
    def members(manifest):
        return {canonical_bytes(row["source_frame_ref"]): row
                for asset in manifest["input_snapshot"]["source_catalog"]["assets"] for row in asset["members"]}
    full = members(second)
    if any(full.get(ref) != row for ref, row in members(first).items()):
        raise ValueError("Sequence evaluation changed construction source bytes or identity")
    return {"recipe_unchanged": True, "construction_frames": len(first_entries),
            "evaluation_frames": len(second_entries),
            "authored_recipe_digest": first["recipe"]["execution"]["authored_recipe_digest"],
            "construction_authored_recipe_digest": first["recipe"]["execution"]["authored_recipe_digest"],
            "replay_authored_recipe_digest": second["recipe"]["execution"]["authored_recipe_digest"],
            "authored_recipe_digests_equal": first["recipe"]["execution"]["authored_recipe_digest"]
                == second["recipe"]["execution"]["authored_recipe_digest"],
            "executable_recipe_digest": sha256(executable_bytes).hexdigest(),
            "executable_recipe_comparison": "canonical_bytes_equal",
            "compiled_plan_digest": first["recipe"]["execution"]["compiled_plan_digest"]}


def validate_generated_sequence_result(candidate, inspected, output_path, result_store):
    """A Code program must publish a real committed replay, not a self-report."""
    program = Path(candidate["path"]).resolve(strict=True)
    if sha256(program.read_bytes()).hexdigest() != candidate["sha256"].removeprefix("sha256:"):
        raise ValueError("Code sequence candidate changed during execution")
    output = Path(output_path).resolve(strict=True)
    if output.stat().st_size > MAX_OUTPUT_BYTES:
        raise ValueError("Code sequence receipt exceeds its evidence bound")
    receipt = json.loads(output.read_text(encoding="utf-8"))
    validate_sequence_receipt(receipt, inspected["manifest"], Path(result_store))
    current = inspect_sequence_program(inspected["manifest_path"],
        expected_digest=inspected["artifact_digest"], expected_indices=inspected["source_indices"])
    if current["closure_hashes"] != inspected["closure_hashes"]:
        raise ValueError("Code sequence execution changed the frozen closure")
    return {"receipt": receipt, "output_path": str(output),
            "output_sha256": sha256(output.read_bytes()).hexdigest(),
            "candidate_sha256": candidate["sha256"], "closure_unchanged": True}


def run_generated_sequence_program(ex, candidate, inspected, project_binding, stage):
    """Execute exact Code-authored CLI bytes through the production workbench."""
    from .generated_code_runtime import run_generated_code
    from .llm_services import worker
    result_store, output_path = ex.output / stage / "results", ex.output / stage / "receipt.json"
    if result_store.exists() or output_path.exists():
        raise ValueError("Code sequence program requires fresh execution outputs")
    runtime = yield from run_generated_code(ex, candidate["path"], expected_digest=candidate["sha256"],
        script_arguments=("--manifest", inspected["manifest_path"], "--result-store", str(result_store),
                          "--output", str(output_path)), project_id=project_binding["project_id"],
        project_revision=project_binding["project_revision"], output=ex.output / stage)
    actual = yield from worker(ex, lambda: validate_generated_sequence_result(
        candidate, inspected, output_path, result_store), operation="fixture.sequence_generated_receipt")
    return {"runtime": runtime, **actual}


class _StopCheckpoint:
    def __init__(self, should_stop):
        self.should_stop = should_stop

    @property
    def is_cancelled(self):
        return bool(self.should_stop())


def run_published_sequence_program(manifest_path, *, expected_digest, result_store,
                                   evidence_root, should_stop=lambda: False) -> dict:
    """Owner paths only: execute no supplied code, GUI, shell or new CV algorithm."""
    deadline = monotonic() + MAX_RUN_SECONDS
    cancellation = _StopCheckpoint(should_stop)
    path = Path(manifest_path).resolve(strict=True)
    if path.name != "manifest.json":
        raise ValueError("Sequence program requires the original published manifest")
    files = read_temporal_replay_files(path, expected_digest=expected_digest,
                                       cancellation=cancellation, deadline=deadline)
    before = _closure_hashes(files)
    manifest = json.loads(files["manifest.json"])
    program_digest = sha256(PROGRAM_BYTES).hexdigest()
    if files["program.py"] != PROGRAM_BYTES or manifest["program_sha256"] != program_digest:
        raise ValueError("Sequence published program integrity failed")
    destination = Path(result_store).resolve()
    evidence = Path(evidence_root).resolve()
    for output in (destination, evidence):
        if output.is_relative_to(path.parent) or path.parent.is_relative_to(output):
            raise ValueError("Sequence execution outputs overlap the immutable artifact")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("Sequence program requires a fresh empty result store")
    evidence.mkdir(parents=True, exist_ok=True)
    stdout_path, stderr_path = evidence / "program-stdout.txt", evidence / "program-stderr.txt"
    safe_env = {key: value for key, value in os.environ.items()
                if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "PYTHONIOENCODING"}}
    wrapper = Path(__file__).with_name("sequence_program_validation.py")
    command = [sys.executable, "-I", str(wrapper), "--manifest", str(path),
               "--expected-digest", expected_digest, "--program-sha256", program_digest,
               "--result-store", str(destination)]
    if should_stop():
        raise RuntimeError("Sequence program execution cancelled before dispatch")
    with stdout_path.open("xb") as stdout_stream, stderr_path.open("xb") as stderr_stream:
        process = subprocess.Popen(command, cwd=evidence, env=safe_env, stdin=subprocess.DEVNULL,
                                   stdout=stdout_stream, stderr=stderr_stream,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            while process.poll() is None:
                if should_stop():
                    raise RuntimeError("Sequence program execution cancelled")
                if monotonic() >= deadline:
                    raise RuntimeError("Sequence program execution timed out")
                if max(stdout_path.stat().st_size, stderr_path.stat().st_size) > MAX_OUTPUT_BYTES:
                    raise RuntimeError("Sequence program execution exceeded output limits")
                try:
                    process.wait(timeout=.2)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    if max(stdout_path.stat().st_size, stderr_path.stat().st_size) > MAX_OUTPUT_BYTES:
        raise RuntimeError("Sequence program execution exceeded output limits")
    after = _closure_hashes(read_temporal_replay_files(
        path, expected_digest=expected_digest, cancellation=cancellation, deadline=deadline))
    if before != after:
        raise ValueError("Sequence published closure changed during program execution")
    stdout, stderr = stdout_path.read_bytes(), stderr_path.read_bytes()
    if process.returncode != 0:
        raise RuntimeError(f"Sequence program failed with exit code {process.returncode}; see {stderr_path}")
    try:
        lines = stdout.decode("utf-8").strip().splitlines()
        receipt = json.loads(lines[-1])
    except (UnicodeError, ValueError, IndexError) as error:
        raise ValueError("Sequence program produced no valid JSON receipt") from error
    validate_sequence_receipt(receipt, manifest, destination)
    if should_stop():
        raise RuntimeError("Sequence program execution cancelled during receipt validation")
    if monotonic() >= deadline:
        raise RuntimeError("Sequence program execution timed out during receipt validation")
    return {"status": "completed", "receipt": receipt, "manifest_path": str(path),
            "program_path": str(path.with_name("program.py")), "script_sha256": program_digest,
            "exit_code": process.returncode, "stdout_path": str(stdout_path), "stderr_path": str(stderr_path),
            "stdout_tail": stdout[-4000:].decode("utf-8", "replace"),
            "stderr_tail": stderr[-4000:].decode("utf-8", "replace"),
            "closure_before": before, "closure_after": after, "closure_unchanged": True}
