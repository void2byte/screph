"""Independent owner observations, exact CSV and decoded PNG output proof."""
import csv
from dataclasses import fields
from datetime import datetime
import io
import math
from pathlib import Path

from .contracts import assert_unchanged, digest_file, regular


def verify_terminal(runtime):
    from runtime.process_host import ProcessTerminalReceipt, ProcessTerminalState
    state, receipt = runtime["state"], runtime["receipt"]
    channels = runtime.get("output", {})
    stdout, stderr = channels.get("final_code.stdout"), channels.get("final_code.stderr")
    if not isinstance(stdout, dict) or not isinstance(stderr, dict):
        raise ValueError("Final Code did not retain stdout/stderr evidence")
    # FinalCode's owner projection removes only the two text tails; reconstruct
    # its typed receipt with the independently retained stream channels.
    required = {field.name for field in fields(ProcessTerminalReceipt)} - {"stdout_tail", "stderr_tail"}
    if not isinstance(receipt, dict) or set(receipt) != required:
        raise ValueError("Final Code receipt has an invalid owner contract shape")
    try:
        typed = ProcessTerminalReceipt(**{**receipt,
            "started_at": datetime.fromisoformat(receipt["started_at"]),
            "completed_at": datetime.fromisoformat(receipt["completed_at"]),
            "stdout_tail": stdout["tail"], "stderr_tail": stderr["tail"]})
    except (TypeError, ValueError, KeyError) as error:
        raise ValueError("Final Code receipt failed its owner validation") from error
    for stream, channel in (("stdout", stdout), ("stderr", stderr)):
        if (set(channel) != {"stream", "tail", "total_bytes", "truncated"}
                or channel["stream"] != stream
                or type(channel["total_bytes"]) is not int
                or channel["total_bytes"] != getattr(typed, stream + "_total_bytes")
                or channel["truncated"] is not getattr(typed, stream + "_truncated")):
            raise ValueError("Final Code stream channel differs from its owner receipt")
    successful_cleanup = {
        ("windows_job", "job_terminated_and_closed"),
        ("linux_owned_session", "session_empty"),
    }
    if (state.get("terminal_state") != "completed" or type(state.get("exit_code")) is not int
            or state["exit_code"] != 0 or state.get("forced_termination") is not False
            or typed.state is not ProcessTerminalState.COMPLETED or typed.exit_code != 0
            or typed.forced_termination or typed.stop_requested or typed.protocol_error
            or (typed.containment, typed.process_tree_cleanup) not in successful_cleanup
            or typed.process_tree_cleanup_error):
        raise ValueError("Final Code has no successful, drained terminal receipt")
    if not typed.stdout_tail.strip():
        raise ValueError("The authored program did not print its required summary")
    if typed.stdout_truncated or typed.stderr_truncated:
        raise ValueError("Program output is truncated; complete stdout cannot be qualified")
    return {"exit_code": 0, "stdout": stdout, "stderr": stderr,
        "containment": typed.containment, "process_tree_cleanup": typed.process_tree_cleanup,
        "owner_receipt_validated": True}


def verify_outputs(package, inputs, *, evaluate=None):
    from PIL import Image
    if evaluate is None:
        from automation_runtime import evaluate_project_cv
        evaluate = evaluate_project_cv
    immutable = assert_unchanged(package)
    output = Path(package["output"])
    csv_path = regular(output / "batchcounts.csv", limit=16_000)
    png_path = regular(output / "contact-sheet.png", limit=20_000_000)
    reader = csv.DictReader(io.StringIO(csv_path.read_text(encoding="utf-8-sig"), newline=""))
    rows = list(reader)
    if reader.fieldnames != ["file", "count", "status"] or len(rows) != 3:
        raise ValueError("Expected exactly three CSV rows with file,count,status")
    expected_order = sorted(inputs, key=lambda item: item.path.name.casefold())
    observations, counts = [], []
    for row, item in zip(rows, expected_order, strict=True):
        owned = Path(package["images"]) / item.path.name
        name = row["file"]
        if not isinstance(name, str) or Path(name).name != owned.name:
            raise ValueError("CSV filenames are missing, duplicated or out of order")
        if name != owned.name and Path(name).resolve(strict=True) != owned.resolve(strict=True):
            raise ValueError("CSV points outside the owned input folder")
        if row["status"] != "ok" or row["count"] != str(item.expected_count) or set(row) != {"file", "count", "status"}:
            raise ValueError("CSV has an error or differs from the independent teaching counts")
        observation = evaluate(package["project"], package["subject_id"], owned).to_dict()
        value = observation.get("metrics", {}).get("contours_count")
        if (observation.get("status") != "ok" or observation.get("method") != "Contours"
                or observation.get("subject_id") != package["subject_id"]
                or observation.get("project_sha256") != immutable["project_sha256"]
                or observation.get("binding_sha256") != immutable["binding_sha256"]
                or type(value) not in {int, float} or not math.isfinite(value)
                or value < 0 or int(value) != value or value != item.expected_count):
            raise ValueError("Independent runtime did not reproduce the exact saved owner result")
        observations.append({"file": owned.name, "count": int(value), "status": observation["status"],
            "project_sha256": observation["project_sha256"], "binding_sha256": observation["binding_sha256"]})
        counts.append(int(value))
    with Image.open(png_path) as image:
        if image.format != "PNG" or not (1 <= image.width <= 8192 and 1 <= image.height <= 8192) or image.width * image.height > 32_000_000:
            raise ValueError("Contact sheet is not a bounded PNG")
        size = [image.width, image.height]
        image.verify()
    with Image.open(png_path) as image:
        image.load()
    assert_unchanged(package)
    return {"csv_path": str(csv_path), "csv_sha256": digest_file(csv_path), "rows": rows,
        "counts": counts, "status": "verified", "independent_owner_observations": observations,
        "annotated_path": str(png_path), "annotated_sha256": digest_file(png_path),
        "source_sha256": [item.sha256 for item in expected_order], "count": len(rows),
        "contact_sheet_size": size, "contact_sheet_validation": "PNG decoded; visual composition shown in Capture",
        "immutable": immutable}
