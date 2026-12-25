"""Bounded recording inputs from a passed native run, without evaluator answers."""
from hashlib import sha256
import json
from pathlib import Path

from application_test_lab.recorded_agent_demo.contracts import digest_text

IDS = {"13": "film-parts-cv", "14": "film-parts-code", "16": "film-banana-people"}
REPO = Path(__file__).resolve().parents[3]


def bounded_json(path, limit=8_000_000):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Recording input is missing or exceeds its bound")
    data = path.read_bytes()
    return json.loads(data), sha256(data).hexdigest()


def scene_prompt(scene_id):
    screenplay, _ = bounded_json(REPO / "experiments/intro_film/screenplay.json")
    rows = screenplay["scenes"]
    prompts = next(row["agentPrompts"] for row in rows if row["id"] == scene_id)
    if len(prompts) != 1:
        raise ValueError("Scene must have one exact prompt")
    if scene_id == "16" and prompts[0] != "Выдели бананы и людей":
        raise ValueError("Banana prompt must remain exact")
    return prompts[0]


def native_context(report_path, scene_id):
    from application_test_lab.intro_film.inputs import load_inputs
    from application_test_lab.journeys.delegated_workflow_fixture import freeze_saved_cv_bindings
    report, report_hash = bounded_json(report_path)
    if report.get("format") != "screph.application-test-run-report.v1":
        raise ValueError("Expected an actual Test Lab run report")
    if (report.get("status") != "passed" or type(report.get("process_exit_code")) is not int
            or report["process_exit_code"] != 0 or report.get("shutdown_status") != "passed"):
        raise ValueError("Recording requires a passed run from a cleanly closed managed process")
    results = [row for row in report["results"] if row["scenario_id"] == "experimental.intro-film-parts"]
    if len(results) != 1 or results[0]["status"] != "passed":
        raise ValueError("Recording requires a passed native parts run")
    evidence = results[0]["evidence"]
    required_scenes = {"parts-source", "parts-region", "parts-configure", "parts-before",
                       "parts-filter", "parts-save", "parts-batch"}
    scene_ids = [row.get("surface") for row in evidence["overview_scenes"]]
    if (evidence.get("demo_scene_errors") or len(scene_ids) != len(set(scene_ids))
            or set(scene_ids) not in (required_scenes, required_scenes | {"parts-agent"})
            or any(row["status"] != "passed" for row in evidence["overview_scenes"])
            or evidence["qualification"]["native_canvas_capture_cv_save_batch"] != "verified_by_steps"):
        raise ValueError("Native run has incomplete scene qualification")
    inputs, receipt = load_inputs(evidence["parts_input_receipt"]["paths_file"])
    if receipt != evidence["parts_input_receipt"]:
        raise ValueError("Native source receipt changed")
    saved = evidence["parts_saved_project"]
    frozen = freeze_saved_cv_bindings(saved["project_path"])
    if any(saved[key] != frozen[key] for key in ("project_sha256", "project_id", "bindings")):
        raise ValueError("Saved native project or binding changed")
    binding = next(row for row in frozen["bindings"] if row["subject_id"] == saved["subject_id"])
    if binding["mode"] != "Contours" or binding["binding_sha256"] != saved["binding_sha256"]:
        raise ValueError("Expected the actual saved Contours binding")
    phase = "before_filter" if scene_id == "13" else "round_parts"
    run = next(row for row in evidence["parts_cv_runs"] if row["phase"] == phase)
    if not run["accepted_publication"] or run["parameters"]["contour_circ_min"] != (0 if scene_id == "13" else .8):
        raise ValueError("Native CV context has the wrong accepted phase")
    frame = evidence["parts_capture"]["frames"][0]
    if frame["sha256"] != inputs[0].sha256 or frame["index"] != 0:
        raise ValueError("Native frame receipt differs from the verified source")
    context = {"format": "screph.intro-film-cv-context.v1", "source_sha256": inputs[0].sha256,
        "source_size": [inputs[0].width, inputs[0].height], "method": "Contours",
        "roi": run["roi"], "parameters": run["parameters"], "recipe_sha256": run["recipe_sha256"],
        "accepted_run_id": run["run_id"]}
    if scene_id == "13":
        from .source_relation import source_attachment_relation
        import cv2
        import numpy as np
        import math
        summaries = []
        for points in run["contours_roi_px"]:
            contour = np.asarray(points, dtype=np.int32).reshape(-1, 1, 2)
            area = float(cv2.contourArea(contour))
            perimeter = float(cv2.arcLength(contour, True))
            summaries.append({"bounds_roi_xywh": list(cv2.boundingRect(contour)),
                "area_px2": round(area, 2), "perimeter_px": round(perimeter, 2),
                "circularity": round(4 * math.pi * area / perimeter ** 2, 6) if perimeter else 0})
        context.update(source_ref=frame["source_ref"], frame_ref=frame["frame_ref"],
            source_image_sha256=frame["source_image_sha256"],
            source_attachment_relation=source_attachment_relation(inputs[0], frame,
                saved["project_path"], frozen["project_sha256"]),
            contour_summary={"coordinate_space": "ROI pixels", "count": len(summaries), "items": summaries})
    if scene_id == "14":
        # The saved source is a genuine owner publication; the model needs its
        # immutable identity and current public API, not the withheld counts.
        context.update(project_path=saved["project_path"], project_id=frozen["project_id"],
            project_sha256=frozen["project_sha256"], subject_id=saved["subject_id"],
            binding_sha256=binding["binding_sha256"])
        from automation_runtime.project_cv import evaluate_project_cv, ProjectCVObservation
        from dataclasses import fields
        import inspect
        names = {field.name for field in fields(ProjectCVObservation)}
        relevant = ["status", "method", "subject_id", "project_sha256", "binding_sha256", "metrics", "detections", "source_regions"]
        if not set(relevant) <= names:
            raise ValueError("Runtime observation contract changed")
        context["runtime_api"] = {"call": "automation_runtime.evaluate_project_cv",
            "signature": str(inspect.signature(evaluate_project_cv)),
            "frame_contract": inspect.getdoc(evaluate_project_cv).split("\n\n")[1],
            "observation_fields": relevant}
    return inputs[0].path, context, {"run_report_sha256": report_hash,
        "run_report": str(Path(report_path).resolve()), "phase": phase,
        "project_sha256": frozen["project_sha256"], "binding_sha256": binding["binding_sha256"]}


def prepare_inputs(scene_id, *, output, report_path=""):
    if scene_id not in IDS:
        raise ValueError("Unknown experimental recording scene")
    output = Path(output)
    directory = output / "inputs"
    directory.mkdir(parents=True, exist_ok=False)
    rows, receipt = [], {}
    def publish(filename, data, kind):
        path = directory / filename
        with path.open("xb") as target:
            target.write(data)
        rows.append({"file": "inputs/" + filename, "sha256": sha256(data).hexdigest(),
                     "size_bytes": len(data), "kind": kind})
    if scene_id in {"13", "14"}:
        source, context, receipt = native_context(report_path, scene_id)
        data = source.read_bytes()
        if sha256(data).hexdigest() != context["source_sha256"]:
            raise ValueError("Native source bytes changed before recording input publication")
        publish(source.name, data, "image")
        data = json.dumps(context, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(data) > 64_000:
            raise ValueError("Native CV context exceeds 64 KB")
        publish("cv_context.json", data, "cv_context")
        if scene_id == "14":
            from ide_interaction.agent_handoff_v2.project_cv_runtime_guide import render_project_cv_runtime_guide
            data = render_project_cv_runtime_guide()
            data = data.encode("utf-8") if isinstance(data, str) else data
            if len(data) > 64_000:
                raise ValueError("Runtime owner guide exceeds 64 KB")
            # Archive the complete owner guide for inspection. The delivered
            # task uses an explicit typed API projection, not silent truncation.
            (output / "owner-runtime-guide.md").write_bytes(data)
            receipt["archived_runtime_guide"] = {"file": "owner-runtime-guide.md",
                "sha256": sha256(data).hexdigest(), "size_bytes": len(data), "delivered_to_model": False}
    else:
        source = REPO / "application_test_lab/fixtures/agent_annotation/bicycle-1.jpg"
        manifest, manifest_hash = bounded_json(source.parent / "manifest.json")
        row = next(row for row in manifest["images"] if row["file"] == source.name)
        data = source.read_bytes()
        if sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Reviewed annotation image changed")
        publish(source.name, data, "image")
        receipt = {"source_manifest_sha256": manifest_hash, "source": str(source),
                   "attribution": "Dave Proffer, CC BY 2.0; fixtures/agent_annotation/NOTICE.md"}
    combined = entry_prompt = scene_prompt(scene_id)
    for row in rows:
        if row["kind"] == "cv_context":
            combined += "\n\n" + row["file"] + ":\n" + (output / row["file"]).read_text(encoding="utf-8")
    receipt["delivered_task_chars"] = len(combined)
    prompt = entry_prompt
    entry = {"prompt": prompt, "prompt_sha256": digest_text(prompt), "inputs": rows, "status": "prepared"}
    (output / "input-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry, receipt
