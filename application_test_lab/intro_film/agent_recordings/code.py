"""Exact model source for review; this module never executes it."""
from hashlib import sha256
import json
from pathlib import Path
import re


def exact_python_source(answer):
    blocks = re.findall(r"```(?:python|py)[ \t]*\r?\n(.*?)```", answer, re.S | re.I)
    if len(blocks) != 1 or not blocks[0].strip():
        raise ValueError("Agent reply must contain exactly one Python fence for review")
    return blocks[0]


def publish_code_for_review(answer, output):
    output = Path(output)
    source = exact_python_source(answer)
    data = source.encode("utf-8")
    path = output / "agent-program.py"
    with path.open("xb") as target:
        target.write(data)
    if path.read_bytes() != data:
        raise ValueError("Exact model source failed read-back")
    receipt = {"file": path.name, "sha256": sha256(data).hexdigest(), "size_bytes": len(data),
        "answer_sha256": sha256(answer.encode("utf-8")).hexdigest(),
        "executed": False, "review_required": True, "source": "exact recorded Agent answer fence"}
    with (output / "code-review.json").open("x", encoding="utf-8") as target:
        json.dump(receipt, target, ensure_ascii=False, indent=2, allow_nan=False)
    return {**receipt, "file": str(path), "receipt_file": str(output / "code-review.json")}


def verify_code_review(answer, output):
    output = Path(output)
    source = exact_python_source(answer).encode("utf-8")
    path = output / "code-review.json"
    if path.stat().st_size > 8192:
        raise ValueError("Code review receipt exceeds bound")
    receipt = json.loads(path.read_bytes())
    if (not isinstance(receipt, dict) or set(receipt) != {"file", "sha256", "size_bytes", "answer_sha256", "executed", "review_required", "source"}
            or receipt["file"] != "agent-program.py" or receipt["executed"] is not False
            or receipt["review_required"] is not True or receipt["source"] != "exact recorded Agent answer fence"
            or receipt["answer_sha256"] != sha256(answer.encode("utf-8")).hexdigest()
            or receipt["sha256"] != sha256(source).hexdigest() or receipt["size_bytes"] != len(source)
            or (output / receipt["file"]).read_bytes() != source):
        raise ValueError("Code source or review receipt differs from the exact recorded model answer")
    return {**receipt, "file": str(output / receipt["file"]), "verified": True}
