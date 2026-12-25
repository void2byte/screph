"""Source admission and immutable owned inputs; no program execution here."""
from hashlib import sha256
from pathlib import Path
import re
import shutil

from application_test_lab.recorded_agent_demo.contracts import load_recording
from application_test_lab.intro_film.agent_recordings.code import verify_code_review
from application_test_lab.intro_film.agent_recordings.inputs import bounded_json, native_context
from application_test_lab.intro_film.agent_recordings.annotation_contract import verify_inputs
from application_test_lab.intro_film.inputs import load_inputs


def regular(path, *, limit=50_000_000):
    requested = Path(path).absolute()
    for candidate in (requested, *requested.parents):
        if candidate.is_symlink() or candidate.is_junction():
            raise ValueError("Agent Code material cannot contain links or junctions")
    resolved = requested.resolve(strict=True)
    if not resolved.is_file() or resolved.stat().st_size > limit:
        raise ValueError("Agent Code material is not a bounded regular file")
    return resolved


def digest_file(path, *, limit=50_000_000):
    return sha256(regular(path, limit=limit).read_bytes()).hexdigest()


def admit(recording_directory, reviewed_source_sha256, native_run_report, revalidate_project=False):
    """Require exact human-reviewed source and its original native CV context."""
    if not isinstance(reviewed_source_sha256, str) or not re.fullmatch("[0-9a-f]{64}", reviewed_source_sha256):
        raise ValueError("An explicit exact reviewed_source_sha256 is required before execution")
    if not str(recording_directory).strip() or not str(native_run_report).strip():
        raise ValueError("recording_directory and native_run_report are required")
    root = Path(recording_directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Recording directory is missing")
    regular(root / "manifest.json", limit=1_000_000)
    reply = load_recording("film-parts-code", root=root)
    verify_inputs(list(reply.inputs), root)
    for row in reply.inputs:
        regular(root / row["file"])
    regular(root / "agent-program.py")
    regular(root / "code-review.json", limit=8192)
    review = verify_code_review(reply.answer, root)
    if review["sha256"] != reviewed_source_sha256:
        raise ValueError("Reviewed SHA-256 differs from the exact recorded Agent source")
    first, context, native_receipt = native_context(native_run_report, "14")
    contexts = [row for row in reply.inputs if row["kind"] == "cv_context"]
    images = [row for row in reply.inputs if row["kind"] == "image"]
    if len(contexts) != 1 or len(images) != 1:
        raise ValueError("Code recording must have one original frame and one exact CV context")
    archived, _ = bounded_json(root / contexts[0]["file"], limit=64_000)
    comparison = dict(context)
    recipe_proof = None
    if revalidate_project and archived["recipe_sha256"] != context["recipe_sha256"]:
        from ..recipe_identity import prove_import_identity
        recipe_proof = prove_import_identity(root, archived, context)
        comparison["recipe_sha256"] = archived["recipe_sha256"]
    context_relation = verify_replay_context(archived, comparison, revalidate_project=revalidate_project)
    if recipe_proof:
        context_relation["recipe_identity_proof"] = recipe_proof
    if images[0]["sha256"] != context["source_sha256"]:
        raise ValueError("Recording belongs to a different source image")
    native_receipt = {**native_receipt, "recording_context_relation": context_relation}
    report, _ = bounded_json(native_run_report)
    evidence = next(row["evidence"] for row in report["results"]
                    if row["scenario_id"] == "experimental.intro-film-parts")
    batch = evidence.get("parts_batch", {})
    if (batch.get("exit_code") != 0 or batch.get("owned_process_stopped") is not True
            or batch.get("counts") != [6, 6, 5]):
        raise ValueError("Native canonical binding lacks a successful 6/6/5 batch receipt")
    inputs, source_receipt = load_inputs(evidence["parts_input_receipt"]["paths_file"])
    if source_receipt != evidence["parts_input_receipt"] or inputs[0].path != first:
        raise ValueError("Native input receipt changed")
    return {"root": root, "reply": reply, "review": review, "context": context,
            "native_receipt": native_receipt, "inputs": inputs, "source_receipt": source_receipt}


def verify_replay_context(archived, current, *, revalidate_project=False):
    """Keep model inputs immutable; permit an explicitly requalified project copy."""
    if archived == current:
        return {"mode": "original_project"}
    identities = {"accepted_run_id", "project_path", "project_id", "project_sha256", "binding_sha256"}
    required = {"format", "source_sha256", "source_size", "method", "roi", "parameters",
                "recipe_sha256", "subject_id", "runtime_api"}
    if (not revalidate_project or set(archived) != required | identities
            or set(current) != required | identities
            or any(archived[key] != current[key] for key in required)):
        raise ValueError("Recording belongs to a different native project, binding or source")
    return {"mode": "requalified_project", "fresh_generation": False,
            "original_identity": {key: archived[key] for key in sorted(identities)},
            "current_identity": {key: current[key] for key in sorted(identities)},
            "verified_equal_fields": sorted(required)}


def inventory(root):
    """Bounded package membership and content proof, including unexpected mutations."""
    root = Path(root).absolute()
    if any(path.is_symlink() or path.is_junction() for path in (root, *root.parents)):
        raise ValueError("Package root contains a link")
    root = root.resolve(strict=True)
    rows = {}
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Owned package contains a link")
        if path.is_dir():
            continue
        if len(rows) >= 512:
            raise ValueError("Owned package exceeds 512 files")
        path = regular(path)
        total += path.stat().st_size
        if total > 128_000_000:
            raise ValueError("Owned package exceeds 128 MB")
        rows[path.relative_to(root).as_posix()] = digest_file(path)
    return rows


def checkpoint(should_stop):
    if should_stop():
        raise InterruptedError("Agent Code workspace preparation cancelled")


def copy_project(context, destination, *, should_stop=lambda: False):
    """Copy exact canonical bytes and owner-resolved artifacts without ref rewriting."""
    from project_core import resolve_artifact_ref, validate_artifact_ref
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from screen_selector.selector.persistence.project_location import safe_project_path
    from screen_selector.selector.application.temporal_markup_service import temporal_markup_path
    from screen_selector.capture.domain.project_timeline_state import project_timeline_state_path
    from screen_selector.selector.application.frame_bound_image_series_index_service import frame_bound_image_series_index_path
    from application_test_lab.journeys.delegated_workflow_fixture import freeze_saved_cv_bindings
    checkpoint(should_stop)
    source = safe_project_path(context["project_path"]).resolve(strict=True)
    before_sha = digest_file(source)
    package = ProjectPackageReader().read(str(source))
    if not package.ok or Path(package.canonical_project_path).resolve() != source:
        raise ValueError("Expected the native canonical saved project package")
    if before_sha != context["project_sha256"] or package.canonical_content_sha256 != before_sha:
        raise ValueError("Canonical project changed before copying")
    ref = validate_artifact_ref(package.artifact_root_rel)
    artifacts = resolve_artifact_ref(source.parent, ref, require_exists=True)
    artifacts_before = inventory(artifacts)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    target = destination / source.name
    shutil.copyfile(source, target)
    target_artifacts = resolve_artifact_ref(destination, ref)
    target_artifacts.mkdir(parents=True, exist_ok=False)
    for relative, expected in artifacts_before.items():
        checkpoint(should_stop)
        original = resolve_artifact_ref(artifacts, relative, require_exists=True)
        copied = resolve_artifact_ref(target_artifacts, relative)
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(regular(original), copied)
        if digest_file(copied) != expected:
            raise ValueError("Copied project artifact changed")
    sidecars = {}
    for helper in (temporal_markup_path, project_timeline_state_path, frame_bound_image_series_index_path):
        checkpoint(should_stop)
        original = helper(source)
        if not original.exists():
            continue
        original = regular(original)
        relative = original.relative_to(source.parent).as_posix()
        copied = resolve_artifact_ref(destination, validate_artifact_ref(relative))
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, copied)
        sidecars[str(original)] = digest_file(original)
        if digest_file(copied) != sidecars[str(original)]:
            raise ValueError("Copied project sidecar changed")
    frozen = freeze_saved_cv_bindings(target)
    binding = next(row for row in frozen["bindings"] if row["subject_id"] == context["subject_id"])
    if (frozen["project_sha256"] != before_sha or frozen["project_id"] != context["project_id"]
            or binding["binding_sha256"] != context["binding_sha256"] or binding["mode"] != "Contours"):
        raise ValueError("Owned canonical copy changed the saved binding")
    if not ProjectPackageReader().read(str(target)).ok:
        raise ValueError("Owned canonical project package failed its owner validation")
    if digest_file(source) != before_sha or inventory(artifacts) != artifacts_before:
        raise ValueError("Native project changed while copying")
    return target, {"source": str(source), "source_sha256": before_sha,
        "source_artifacts": str(artifacts), "source_artifact_hashes": artifacts_before,
        "source_sidecar_hashes": sidecars, "owned_root": str(destination),
        "owned_hashes": inventory(destination), "binding_sha256": binding["binding_sha256"]}


def materialize(admission, destination, *, should_stop=lambda: False):
    checkpoint(should_stop)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    source = regular(admission["review"]["file"])
    if digest_file(source) != admission["review"]["sha256"]:
        raise ValueError("Reviewed source changed before workspace creation")
    script = destination / "agent-program.py"
    shutil.copyfile(source, script)
    images = destination / "images"
    images.mkdir()
    source_images = {}
    for item in admission["inputs"]:
        checkpoint(should_stop)
        original = regular(item.path, limit=16_000_000)
        if digest_file(original) != item.sha256:
            raise ValueError("Reviewed source image changed before copying")
        copied = images / original.name
        shutil.copyfile(original, copied)
        if digest_file(copied) != item.sha256:
            raise ValueError("Owned input copy differs from reviewed source")
        source_images[str(original)] = item.sha256
    project, project_proof = copy_project(admission["context"], destination / "canonical", should_stop=should_stop)
    output = destination / "results"
    # The exact authored CLI creates its new output directory itself.
    proof = {"script_source": str(source), "script_sha256": admission["review"]["sha256"],
        "source_images": source_images, "owned_images": inventory(images), "project": project_proof}
    result = {"root": destination, "script": script, "script_sha256": proof["script_sha256"],
        "images": images, "output": output, "project": project,
        "subject_id": admission["context"]["subject_id"], "proof": proof}
    assert_unchanged(result)
    return result


def assert_unchanged(package):
    proof = package["proof"]
    if (digest_file(proof["script_source"]) != proof["script_sha256"]
            or digest_file(package["script"]) != proof["script_sha256"]
            or inventory(package["images"]) != proof["owned_images"]):
        raise ValueError("Reviewed source or owned images changed")
    for path, expected in proof["source_images"].items():
        if digest_file(path) != expected:
            raise ValueError("Original input image changed")
    project = proof["project"]
    if (digest_file(project["source"]) != project["source_sha256"]
            or inventory(project["source_artifacts"]) != project["source_artifact_hashes"]
            or inventory(project["owned_root"]) != project["owned_hashes"]):
        raise ValueError("Canonical project package or binding changed")
    for path, expected in project["source_sidecar_hashes"].items():
        if digest_file(path) != expected:
            raise ValueError("Original project sidecar changed")
    return {"status": "unchanged", "source_sha256": proof["script_sha256"],
            "project_sha256": project["source_sha256"], "binding_sha256": project["binding_sha256"]}
