"""Closed formats of a user's request and of a signed program change. Standard library only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import secrets

REQUEST_SCHEMA = "screph.change-request.v1"
CHANGE_SCHEMA = "screph.program-change.v1"
SIGNED_SCHEMA = "screph.signed-change.v1"
REQUEST_KINDS = ("error", "change")
EXECUTIONS = ("source", "packaged")
VIEW_TARGETS = ("widget", "action", "tab")
VIEW_OPERATIONS = ("hide", "rename", "min_width")
EXTENSION_MANIFEST = "screph-plugin.json"

MAX_REQUEST_BYTES = 32 * 1024
MAX_SIGNED_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_MODULES = 64
MAX_VIEW_RECORDS = 64
MAX_REQUEST_TEXT = 4000
MAX_OFFER_DAYS = 90
CLOCK_SKEW = timedelta(minutes=5)

HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
CHANGE_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.ASCII)
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_.-]{0,63}", re.ASCII)
_WINDOW = re.compile(r"[a-z][a-z0-9_]{0,31}", re.ASCII)
_VIEW_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,95}", re.ASCII)
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}", re.ASCII)
# Characters that change how a line looks without being visible in it.
_HIDDEN = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
                     "\ud800-\udfff\U000e0000-\U000e007f]")
_SURROGATE = re.compile("[\ud800-\udfff]")


class ChangeRefused(ValueError):
    """A document, a signature or a state does not allow the operation. ``code`` is stable."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def need(condition: object, code: str, detail: str = "") -> None:
    if not condition:
        raise ChangeRefused(code, detail)


def canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_digest(data: bytes) -> str:
    """Hash of a source file that is equal for LF and CRLF copies."""
    return digest(data.replace(b"\r\n", b"\n"))


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    need(len(result) == len(pairs), "json_duplicate_key")
    return result


def read_json(data: bytes, limit: int) -> object:
    """Parse strictly: a size limit, UTF-8, no repeated keys, no NaN."""
    need(isinstance(data, bytes) and len(data) <= limit, "document_too_large")

    def constant(_name: str) -> object:
        raise ChangeRefused("json_invalid")

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=constant)
    except ChangeRefused:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ChangeRefused("json_invalid") from None


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def time_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_time(value: object, code: str) -> datetime:
    need(isinstance(value, str) and _TIME.fullmatch(value), code)
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ChangeRefused(code) from None


def _fields(value: object, names: set[str], code: str) -> dict:
    need(isinstance(value, dict) and set(value) == names, code)
    return value


def _text(value: object, limit: int, code: str, *, lines: bool = False, empty: bool = False) -> str:
    need(isinstance(value, str) and len(value) <= limit and (empty or value.strip())
         and not _HIDDEN.search(value) and (lines or "\n" not in value and "\t" not in value), code)
    return value


def _program(value: object, code: str) -> dict:
    item = _fields(value, {"version", "execution", "revision"}, code)
    need(isinstance(item["version"], str) and _VERSION.fullmatch(item["version"])
         and item["execution"] in EXECUTIONS
         and (item["revision"] is None
              or isinstance(item["revision"], str) and _VERSION.fullmatch(item["revision"])), code)
    return item


# --- The request -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RequestDocument:
    """What a person asked for. ``raw`` is stored and forwarded byte for byte."""

    raw: bytes
    sha256: str
    installation: str
    kind: str
    text: str
    context_sha256: str | None
    program: dict
    created_at: str


def new_request(*, installation: str, kind: str, text: str, program: dict,
                context_sha256: str | None = None, now: datetime | None = None) -> RequestDocument:
    return read_request(canonical({
        "schema": REQUEST_SCHEMA, "nonce": secrets.token_hex(32), "installation": installation,
        "kind": kind, "text": text, "context_sha256": context_sha256, "program": program,
        "created_at": time_text(now or utc_now()),
    }))


def read_request(raw: bytes) -> RequestDocument:
    code = "request_invalid"
    item = _fields(read_json(raw, MAX_REQUEST_BYTES),
                   {"schema", "nonce", "installation", "kind", "text", "context_sha256", "program",
                    "created_at"}, code)
    need(item["schema"] == REQUEST_SCHEMA and item["kind"] in REQUEST_KINDS, code)
    for name in ("nonce", "installation"):
        need(isinstance(item[name], str) and HEX64.fullmatch(item[name]), code)
    context = item["context_sha256"]
    need(context is None or isinstance(context, str) and HEX64.fullmatch(context), code)
    # A person's own words may hold any character, so only the size is limited here.
    need(isinstance(item["text"], str) and item["text"].strip() and not _SURROGATE.search(item["text"])
         and len(item["text"]) <= MAX_REQUEST_TEXT, code)
    _program(item["program"], code)
    read_time(item["created_at"], code)
    need(canonical(item) == raw, code, "not canonical")
    return RequestDocument(raw, digest(raw), item["installation"], item["kind"], item["text"],
                           context, item["program"], item["created_at"])


# --- The change ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModuleFile:
    path: str
    base_sha256: str | None  # None: the change adds this module
    content: bytes

    @property
    def sha256(self) -> str:
        return digest(self.content)

    @property
    def is_package(self) -> bool:
        return self.path.endswith("/__init__.py")

    @property
    def module(self) -> str:
        name = self.path.removesuffix("/__init__.py") if self.is_package else self.path.removesuffix(".py")
        return name.replace("/", ".")


@dataclass(frozen=True, slots=True)
class Extension:
    id: str
    files: dict[str, bytes]


@dataclass(frozen=True, slots=True)
class ProgramChange:
    """The verified content of one signed change."""

    id: str
    revision: int
    request_number: int
    request_sha256: str
    installation: str
    title: str
    summary: str
    issued_at: datetime
    expires_at: datetime
    base: dict
    supersedes: tuple[str, ...]
    modules: tuple[ModuleFile, ...]
    view: tuple[dict, ...]
    extension: Extension | None


def read_view_record(value: object) -> dict:
    """One presentation change. It names a control and an operation and carries no code."""
    code = "view_record_invalid"
    item = _fields(value, {"window", "target", "path", "operation", "value"}, code)
    operation, setting = item["operation"], item["value"]
    need(isinstance(item["window"], str) and _WINDOW.fullmatch(item["window"])
         and item["target"] in VIEW_TARGETS and operation in VIEW_OPERATIONS
         and isinstance(item["path"], str) and len(item["path"]) <= 512
         and all(_VIEW_NAME.fullmatch(part) for part in item["path"].split("/")), code)
    if operation == "hide":
        need(setting is None, code)
    elif operation == "rename":
        _text(setting, 80, code)
    else:
        need(type(setting) is int and 24 <= setting <= 600 and item["target"] == "widget", code)
    return dict(item)


def python_encoding(data: bytes) -> str | None:
    """The encoding in which Python reads this source, or None when its first lines name an unknown one."""
    import codecs
    from io import BytesIO
    from tokenize import detect_encoding

    try:
        return codecs.lookup(detect_encoding(BytesIO(data).readline)[0]).name
    except (LookupError, SyntaxError):
        return None


def _file_content(item: dict, code: str) -> bytes:
    need(isinstance(item["content"], str) and not _SURROGATE.search(item["content"]), code)
    data = item["content"].encode("utf-8")
    need(len(data) <= MAX_FILE_BYTES and b"\r" not in data and b"\0" not in data
         and item["sha256"] == digest(data), code, str(item.get("path")))
    # With another coding line Python would run other code than the one that is shown to people.
    need(not item["path"].endswith(".py") or python_encoding(data) in ("utf-8", "utf-8-sig"), code, "coding line")
    return data


def _modules(value: object) -> tuple[ModuleFile, ...]:
    from .paths import check_module_path

    code = "change_module_invalid"
    need(isinstance(value, list) and len(value) <= MAX_MODULES, code)
    files = []
    for raw in value:
        item = _fields(raw, {"path", "base_sha256", "sha256", "content"}, code)
        check_module_path(item["path"])
        base = item["base_sha256"]
        need(base is None or isinstance(base, str) and HEX64.fullmatch(base), code)
        files.append(ModuleFile(item["path"], base, _file_content(item, code)))
        need(base != files[-1].sha256, code, "unchanged file")
    names = [item.module.casefold() for item in files]
    need(len(set(names)) == len(names), code, "repeated module")
    return tuple(files)


def _extension(value: object) -> Extension | None:
    from .paths import check_extension_path

    if value is None:
        return None
    code = "change_extension_invalid"
    item = _fields(value, {"id", "files"}, code)
    need(isinstance(item["id"], str) and _IDENTIFIER.fullmatch(item["id"])
         and isinstance(item["files"], list) and 0 < len(item["files"]) <= MAX_MODULES, code)
    files: dict[str, bytes] = {}
    for raw in item["files"]:
        entry = _fields(raw, {"path", "sha256", "content"}, code)
        check_extension_path(entry["path"])
        need(entry["path"].casefold() not in {name.casefold() for name in files}, code, "repeated file")
        files[entry["path"]] = _file_content(entry, code)
    need(EXTENSION_MANIFEST in files, code, "no manifest")
    return Extension(item["id"], files)


def read_change(raw: bytes) -> ProgramChange:
    """Read the signed bytes. Call only after their signature was verified."""
    code = "change_invalid"
    item = _fields(read_json(raw, MAX_SIGNED_BYTES),
                   {"schema", "id", "revision", "request", "installation", "title", "summary", "issued_at",
                    "expires_at", "base", "supersedes", "parts"}, code)
    need(item["schema"] == CHANGE_SCHEMA and isinstance(item["id"], str) and CHANGE_ID.fullmatch(item["id"])
         and type(item["revision"]) is int and 1 <= item["revision"] <= 100000
         and isinstance(item["installation"], str) and HEX64.fullmatch(item["installation"]), code)
    request = _fields(item["request"], {"number", "sha256"}, code)
    need(type(request["number"]) is int and 0 < request["number"] < 2**53
         and isinstance(request["sha256"], str) and HEX64.fullmatch(request["sha256"]), code)
    issued, expires = read_time(item["issued_at"], code), read_time(item["expires_at"], code)
    need(issued < expires <= issued + timedelta(days=MAX_OFFER_DAYS), code, "offer period")
    supersedes = item["supersedes"]
    need(isinstance(supersedes, list) and len(supersedes) <= 16 and len(set(map(str, supersedes))) == len(supersedes)
         and all(isinstance(other, str) and CHANGE_ID.fullmatch(other) and other != item["id"]
                 for other in supersedes), code)
    parts = _fields(item["parts"], {"modules", "view", "extension"}, code)
    need(isinstance(parts["view"], list) and len(parts["view"]) <= MAX_VIEW_RECORDS, code)
    change = ProgramChange(
        id=item["id"], revision=item["revision"], request_number=request["number"],
        request_sha256=request["sha256"], installation=item["installation"],
        title=_text(item["title"], 120, code), summary=_text(item["summary"], 2000, code, lines=True),
        issued_at=issued, expires_at=expires, base=_program(item["base"], code), supersedes=tuple(supersedes),
        modules=_modules(parts["modules"]), view=tuple(read_view_record(record) for record in parts["view"]),
        extension=_extension(parts["extension"]))
    need(change.modules or change.view or change.extension, code, "empty change")
    return change


def change_payload(*, change_id: str, revision: int, request: RequestDocument, request_number: int, title: str,
                   summary: str, base: dict, modules: list[tuple[str, str | None, bytes]] = (),
                   view: list[dict] = (), extension: tuple[str, dict[str, bytes]] | None = None,
                   supersedes: list[str] = (),
                   now: datetime | None = None, offer_days: int = 30) -> bytes:
    """Build the bytes that the developer signs and check them with the client's own reader."""
    issued = now or utc_now()

    def text_file(path: str, data: bytes) -> dict:
        return {"path": path, "sha256": digest(data), "content": data.decode("utf-8")}

    raw = canonical({
        "schema": CHANGE_SCHEMA, "id": change_id, "revision": revision,
        "request": {"number": request_number, "sha256": request.sha256}, "installation": request.installation,
        "title": title, "summary": summary, "issued_at": time_text(issued),
        "expires_at": time_text(issued + timedelta(days=offer_days)), "base": base,
        "supersedes": list(supersedes),
        "parts": {
            "modules": [{**text_file(path, data), "base_sha256": before} for path, before, data in modules],
            "view": list(view),
            "extension": None if extension is None else {
                "id": extension[0], "files": [text_file(path, data) for path, data in extension[1].items()]},
        },
    })
    read_change(raw)
    return raw
