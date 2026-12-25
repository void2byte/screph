"""Extract one authored Python block verbatim; never repair or synthesize code."""
import ast
from hashlib import sha256
from pathlib import Path
import re
from shutil import copyfile

from ..applied_cv_demo.assets import load_photo

FENCE = re.compile(r"^```([^\r\n]*)\r?\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
ALLOWED_IMPORTS = frozenset({"__future__", "argparse", "pathlib", "csv", "json", "math", "sys",
                             "typing", "collections", "numpy", "cv2"})


def extract_python(answer):
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Recorded Code answer is empty")
    blocks = FENCE.findall(answer)
    if len(blocks) != 1 or blocks[0][0].strip().lower() not in {"python", "py"}:
        raise ValueError("Recorded Code answer must contain exactly one fenced Python program")
    source = blocks[0][1]
    tree = ast.parse(source, filename="recorded-agent-main.py")
    compile(tree, "recorded-agent-main.py", "exec")
    for node in ast.walk(tree):
        imports = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                   else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        if any(name.split(".", 1)[0] not in ALLOWED_IMPORTS for name in imports):
            raise ValueError("Recorded program imports a dependency outside the offline photo task")
        if isinstance(node, ast.ImportFrom) and node.level:
            raise ValueError("Recorded program cannot import a relative executable module")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {
                "eval", "exec", "__import__", "input", "breakpoint"}:
            raise ValueError("Recorded program contains an interactive or dynamic execution call")
    if not tree.body:
        raise ValueError("Recorded Code answer contains no program")
    return source


def materialize(reply, root):
    """Publish exact code and exact declared photo in a fresh task workspace."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    asset = load_photo("coins")
    if not any(row["kind"] == "image" and row["file"] == "applied_cv/coins.png"
               and row["sha256"] == asset.provenance["sha256"]
               and row["size_bytes"] == asset.provenance["size_bytes"] for row in reply.inputs):
        raise ValueError("Recorded code was authored for another photograph")
    source = extract_python(reply.answer)
    script = root / "main.py"
    script.write_bytes(source.encode("utf-8"))
    images = root / "images"
    images.mkdir()
    photograph = images / "coins.png"
    copyfile(asset.path, photograph)
    return {"root": root, "script": script, "source": source, "photograph": photograph,
            "script_sha256": sha256(script.read_bytes()).hexdigest(),
            "photo_sha256": asset.provenance["sha256"], "recording_sha256": reply.sha256}
