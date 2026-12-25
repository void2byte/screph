"""Bounded Agent transport cassettes; native tools retain all authority.

The ROI session validates current owners before projecting its semantic input.
Archived responses stay intact; only an audited status-job correlation may be
rebound on delivery. Replay never restores approval or result authority.
"""
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Event, Lock

from llm.core.contracts import LLMInvokeResponse
from llm.core.errors import LLMCancelledError
from .auto_tune_runtime import canonical, read_bounded

FORMAT = "screph.ros-film.roi-agent-transport.v1"
MAX_CALLS = 5
MAX_DOCUMENT = 4_000_000
MAX_IMAGE = 24_000_000
MAX_RESPONSE = 65_536


def _first_difference(left, right, path=""):
    """Report a structural location only; prompts/credentials stay in the archive."""
    if type(left) is not type(right):
        return path
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return path + "/<keys>"
        for key in left:
            if left[key] != right[key]:
                return _first_difference(left[key], right[key], path + "/" + key)
    elif isinstance(left, list) and len(left) == len(right):
        for index, item in enumerate(left):
            if item != right[index]:
                return _first_difference(item, right[index], path + "/" + str(index))
    return path


class EphemeralBindings:
    """Path-specific current-owner values; no wildcard/recursive ID stripping."""

    def __init__(self):
        self.paths = {}

    def bind(self, pointer, label, value):
        if (not isinstance(pointer, str) or not pointer.startswith("/")
                or not isinstance(label, str) or not label
                or not isinstance(value, (str, int)) or isinstance(value, bool)
                or value == "" or pointer in self.paths):
            raise ValueError("Invalid explicit ephemeral binding")
        self.paths[pointer] = (label, value)

    def project(self, payload):
        projected = json.loads(canonical(payload))
        for pointer, (label, expected) in sorted(self.paths.items()):
            parts = [p.replace("~1", "/").replace("~0", "~") for p in pointer[1:].split("/")]
            owner = projected
            try:
                for part in parts[:-1]:
                    owner = owner[int(part)] if isinstance(owner, list) else owner[part]
                key = int(parts[-1]) if isinstance(owner, list) else parts[-1]
                if owner[key] != expected or type(owner[key]) is not type(expected):
                    raise ValueError("Ephemeral binding does not match its current owner")
                owner[key] = {"recording_ephemeral": label}
            except (KeyError, IndexError, TypeError) as error:
                raise ValueError("Ephemeral binding path is absent") from error
        return projected


def request_projection(request, bindings):
    """Keep model settings, system/tool contracts and image bytes strict."""
    if not request.image_path or request.image_paths:
        raise ValueError("ROI Agent cassette requires one real input image")
    image = read_bounded(request.image_path, MAX_IMAGE)
    payload = json.loads(request.user_prompt)
    contract = {name: getattr(request, name) for name in (
        "feature", "profile_id", "model_id", "system_prompt", "temperature",
        "max_tokens", "response_format", "preserve_image_resolution",
        "allow_tool_calls_passthrough", "timeout_seconds", "retry_count", "stream")}
    contract.update(user_payload=bindings.project(payload),
        expected_profile=asdict(request.expected_profile) if request.expected_profile else None,
        image_sha256=sha256(image).hexdigest(), image_bytes=len(image))
    if len(canonical(contract)) > MAX_DOCUMENT // 2:
        raise ValueError("Agent request exceeds cassette limit")
    return contract, image


def _skill_system_projection(system, *, catalog):
    """Project only the last typed skill catalog; all preceding instructions stay exact."""
    body, separator, encoded = system.rpartition("\n")
    if not separator:
        raise ValueError("Agent skill catalog is not the final system prompt block")
    rows = json.loads(encoded)
    fields = {"skill_ref", "name", "description", "source", "modes", "stages", "agents", "version"}
    if not isinstance(rows, list) or not rows:
        raise ValueError("Agent skill catalog is invalid")
    refs = set()
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or set(row) != fields
                or any(not isinstance(row[key], str) for key in (
                    "skill_ref", "name", "description", "source", "version"))
                or any(not isinstance(row[key], list) or not all(isinstance(v, str) for v in row[key])
                       for key in ("modes", "stages", "agents"))
                or not row["skill_ref"].startswith("skill:") or row["skill_ref"] in refs):
            raise ValueError("Agent skill catalog row is invalid")
        refs.add(row["skill_ref"])
        row["skill_ref"] = {"recording_ephemeral": "skill.catalog." + str(index)}
    # The current prompt must contain the exact live owner's catalog, including
    # its guidance and references. Archived catalogs are integrity-pinned data.
    if catalog is not None and not system.endswith("\n" + catalog):
        raise ValueError("Agent skill catalog differs from the current turn owner")
    return {"body": body, "catalog": rows}


def comparable_requests(current, archived, skill_turn):
    if skill_turn is None:
        return current, archived
    catalog = skill_turn.prompt_catalog()
    if not catalog:
        return current, archived
    return ({**current, "system_prompt": _skill_system_projection(current["system_prompt"], catalog=catalog)},
            {**archived, "system_prompt": _skill_system_projection(archived["system_prompt"], catalog=None)})


class AgentRecordingRuntime:
    """One authored turn, at most five transport calls; replay has no delegate."""

    def __init__(self, directory, *, mode, binding, bindings_for_request,
                 delegate=None, manifest_sha256=None, prefix_directory=None):
        if mode not in {"record", "replay", "recover", "resume"}:
            raise ValueError("Unknown Agent recording mode")
        if (mode == "resume") != (prefix_directory is not None):
            raise ValueError("Only resume needs a separate pinned prefix directory")
        self.directory, self.mode = Path(directory), mode
        self.binding = json.loads(canonical(binding))
        self.bindings_for_request = bindings_for_request
        self.delegate = delegate if mode in {"record", "resume"} else None
        self.cancel, self._lock = Event(), Lock()
        self.in_flight, self.finished, self.failed = False, False, False
        self.calls, self.rows, self.document = 0, [], None
        self.delivery_audit = []
        self.recipe_equivalence_proofs = []
        self.prefix_rows, self.parent_capture = [], None
        self.live_calls = 0
        self.skill_turn = None
        if mode in {"record", "resume"} and delegate is None:
            raise ValueError("Authoring requires an explicit real model transport")
        if mode == "record":
            self.directory.mkdir(parents=True, exist_ok=False)
            self._write_new("binding.json", {"format": FORMAT, "binding": self.binding})
        else:
            source = Path(prefix_directory) if mode == "resume" else self.directory
            if mode == "resume" and self.directory.resolve().is_relative_to(source.resolve()):
                raise ValueError("Resume must not overwrite its source capture")
            raw = read_bounded(source / ("capture.json" if mode in {"recover", "resume"} else "recording.json"), MAX_DOCUMENT)
            if not manifest_sha256 or sha256(raw).hexdigest() != manifest_sha256:
                raise ValueError("Agent cassette manifest integrity mismatch")
            self.document = json.loads(raw)
            if self.document.get("format") != FORMAT or self.document.get("binding") != self.binding:
                raise ValueError("Agent cassette source, ROI, goal or recipe mismatch")
            entries = self.document.get("calls", [])
            if not 1 <= len(entries) <= MAX_CALLS:
                raise ValueError("Agent cassette invocation count is invalid")
            if mode == "resume":
                if len(entries) >= MAX_CALLS or self.document.get("origin_model_invocations") != len(entries):
                    raise ValueError("Resume prefix has no remaining bounded model calls")
                self.directory.mkdir(parents=True, exist_ok=False)
                self.parent_capture = {"manifest_sha256": manifest_sha256,
                    "prefix_calls": len(entries), "origin_model_invocations": len(entries)}
                self._write_new("binding.json", {"format": FORMAT, "binding": self.binding,
                                                "resumed_from": self.parent_capture})
            for index, entry in enumerate(entries, 1):
                name = f"call-{index:02d}.json"
                if entry.get("file") != name:
                    raise ValueError("Agent cassette call sequence is invalid")
                data = read_bounded(source / name, MAX_DOCUMENT)
                if sha256(data).hexdigest() != entry.get("sha256"):
                    raise ValueError("Agent cassette call integrity mismatch")
                row = json.loads(data)
                image_name = f"image-{index:02d}.bin"
                image = read_bounded(source / image_name, MAX_IMAGE)
                if (sha256(image).hexdigest() != row["request"]["image_sha256"]
                        or len(image) != row["request"]["image_bytes"]):
                    raise ValueError("Agent cassette image integrity mismatch")
                if len(row["response"]["text"].encode("utf-8")) > MAX_RESPONSE:
                    raise ValueError("Agent cassette response exceeds limit")
                if mode == "resume":
                    # Copy the very bytes whose hashes were checked, never rewrite
                    # original prompts/responses or reuse archived owner receipts.
                    with (self.directory / name).open("xb") as stream:
                        stream.write(data)
                    with (self.directory / image_name).open("xb") as stream:
                        stream.write(image)
                    self.prefix_rows.append(row)
                    self.rows.append(dict(entry))
                else:
                    self.rows.append(row)
            if mode == "resume":
                self._publish_capture()

    def _publish_capture(self):
        document = {"format": FORMAT, "binding": self.binding, "calls": self.rows,
                    "origin_model_invocations": len(self.prefix_rows) + self.live_calls}
        if self.parent_capture is not None:
            document["resumed_from"] = self.parent_capture
        pending = self.directory / "capture.pending"
        with pending.open("xb") as stream:
            stream.write(canonical(document))
        pending.replace(self.directory / "capture.json")

    def _write_new(self, name, document):
        raw = canonical(document)
        if len(raw) > MAX_DOCUMENT:
            raise ValueError("Agent cassette document exceeds limit")
        with (self.directory / name).open("xb") as stream:
            stream.write(raw)
        return {"file": name, "sha256": sha256(raw).hexdigest(), "size_bytes": len(raw)}

    def invoke(self, request):
        if not self._lock.acquire(blocking=False):
            raise ValueError("Agent cassette rejects concurrent invocations")
        try:
            self._check_cancel(request)
            if self.failed or self.finished or self.calls >= MAX_CALLS:
                raise ValueError("Agent cassette invocation budget exhausted")
            self.calls += 1  # A failed attempt is never silently retried.
            bindings = self.bindings_for_request(request)
            contract, image = request_projection(request, bindings)
            replay_rows = self.prefix_rows if self.mode == "resume" else self.rows
            if self.mode in {"replay", "recover"} or self.mode == "resume" and self.calls <= len(replay_rows):
                if self.calls > len(replay_rows):
                    raise ValueError("Agent cassette has no further recorded response")
                row = replay_rows[self.calls - 1]
                compare_request = getattr(bindings, "comparison_request", None)
                if compare_request is not None:
                    contract, proof = compare_request(contract, row)
                    if proof:
                        self.recipe_equivalence_proofs.append({"call": self.calls, **proof})
                current, archived = comparable_requests(contract, row["request"], self.skill_turn)
                if current != archived:
                    raise ValueError("Current Agent request differs from recorded request at "
                                     + _first_difference(current, archived))
                self._check_cancel(request)
                response = row["response"]
                delivered = self._deliver_response(bindings, response["text"], row.get("response_binding"))
                if request.on_stream_delta:
                    request.on_stream_delta(delivered)
                # Provider usage/IDs stay exclusively in archived provenance.
                return LLMInvokeResponse(text=delivered, profile_id=request.profile_id,
                    model=request.model_id, warnings=("Recorded Agent response; zero live model calls.",))
            with (self.directory / f"image-{self.calls:02d}.bin").open("xb") as stream:
                stream.write(image)
            self.in_flight = True
            try:
                original_cancel = request.cancel_requested
                self.live_calls += 1
                # Reserve the attempt durably before crossing the real boundary.
                # An interrupted/failed provider call cannot later disappear
                # from a resumed task's five-call budget merely lacking a reply.
                self._publish_capture()
                response = self.delegate.invoke(replace(request, retry_count=0,
                    cancel_requested=lambda: self.cancel.is_set() or bool(original_cancel and original_cancel())))
            finally:
                self.in_flight = False
            if len(response.text.encode("utf-8")) > MAX_RESPONSE:
                raise ValueError("Agent response exceeds cassette limit")
            row = {"request": contract, "response": asdict(response),
                "original_user_prompt": request.user_prompt,
                "ephemeral_bindings": bindings.paths,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "client_request_id": request.client_request_id, "effective_retry_count": 0}
            describe_response = getattr(bindings, "describe_response", None)
            response_error = None
            if describe_response is not None:
                try:
                    row["response_binding"] = describe_response(response.text)
                except (ValueError, TypeError, KeyError) as exc:
                    # Preserve the paid response even when its tool selection is
                    # outside this finite demonstration's admission contract.
                    row["response_projection_error"] = str(exc)
                    response_error = exc
            self.rows.append(self._write_new(f"call-{self.calls:02d}.json", row))
            self._publish_capture()
            if response_error is not None:
                raise response_error
            self._check_cancel(request)
            return response
        except Exception:
            self.failed = True
            raise
        finally:
            self._lock.release()

    def _deliver_response(self, bindings, text, recorded_binding):
        rebind = getattr(bindings, "rebind_response", None)
        if rebind is None:
            if recorded_binding is not None:
                raise ValueError("Agent response binding has no current owner")
            return text
        delivered, audit = rebind(text, recorded_binding)
        if audit:
            self.delivery_audit.append({"call": self.calls, **audit})
        return delivered

    def _check_cancel(self, request):
        if self.cancel.is_set() or request.cancel_requested and request.cancel_requested():
            raise LLMCancelledError("Agent cassette invocation cancelled")

    def finish(self, *, native_result, owner_receipt):
        if (self.failed or self.in_flight or self.finished or not self.calls or not owner_receipt
                or self.calls != len(self.rows)):
            raise ValueError("Agent cassette requires a complete fresh owner receipt")
        if self.mode != "replay":
            calls = self.rows if self.mode in {"record", "resume"} else self.document["calls"]
            self.document = {"format": FORMAT, "binding": self.binding, "calls": calls,
                "origin_model_invocations": len(calls), "native_result": native_result,
                "owner_receipt": owner_receipt}
            if self.parent_capture is not None:
                self.document["resumed_from"] = self.parent_capture
            self._write_new("recording.json", self.document)
        self.finished = True
        raw = read_bounded(self.directory / "recording.json", MAX_DOCUMENT)
        return {"mode": self.mode, "manifest_sha256": sha256(raw).hexdigest(),
            "transport_responses": self.calls, "model_invocations": self.live_calls,
            "origin_model_invocations": self.document["origin_model_invocations"],
            "resumed_from": self.parent_capture,
            "fresh_owner_receipt": owner_receipt, "historical_authority_restored": False,
            "recipe_equivalence_proofs": list(self.recipe_equivalence_proofs),
            "response_rebindings": list(self.delivery_audit)}
