"""Agent/MCP route to recordings of user actions: from a window of any machine to a described clip.

The owner is ``FolderRecordings`` of the Selector window, the same one its recording window drives. A
person works in the recorded program; an agent starts and ends the recording, reads the steps and puts
the recording on the timeline as one clip. Slow steps are jobs: the command returns a job id at once and
``capture.recording_status`` reads its outcome. A free connection command belongs to the user's window
and to the command line: an agent names a machine, it does not supply a program to run.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner, scope_digest

ADAPTER_KEY = "action_recording"
COMPETENCE = "capture"
STATUS = "capture.recording_status"
WINDOWS = "capture.list_recording_windows"
START = "capture.start_action_recording"
CONTROL = "capture.control_action_recording"
ADD = "capture.add_action_recording"
STEPS = "capture.read_recorded_steps"
JOB_ACTIONS = frozenset({WINDOWS, START, CONTROL, ADD})
STEP_PAGE = 100

_TEXT = {"type": "string", "maxLength": 8000}
_LABEL = {"type": "string", "maxLength": 200}
_FOLDER = {"type": "string", "minLength": 3, "maxLength": 1024}
_JOB = {"type": "string", "pattern": "^recording-[0-9]{1,9}$"}
_RECORDING = {"type": "string", "minLength": 1, "maxLength": 1024,
              "description": "id of a running recording from capture.recording_status, or its folder; the only "
                             "running one when omitted."}


def _object(properties=None, required=(), **extra):
    return {"type": "object", "additionalProperties": False, "required": list(required),
            "properties": properties or {}, **extra}


_MACHINE = {"oneOf": [
    _object({"kind": {"const": "local"}}, ("kind",)),
    _object({"kind": {"const": "ssh"}, "name": {
        "type": "string", "minLength": 1, "maxLength": 255, "pattern": "^[^-\\s][^\\s]*$",
        "description": "Host or alias of the user's SSH configuration; login by key without questions."}},
        ("kind", "name")),
], "description": "The recorded machine; this computer when omitted."}
_WINDOW = _object({
    "process": {"type": "string", "minLength": 1, "maxLength": 260, "description": "Executable name."},
    "title": {"type": "string", "minLength": 1, "maxLength": 512, "description": "Part of the window title."},
    "handle": {"type": "integer", "minimum": 1}}, minProperties=1)

SCHEMAS = {
    STATUS: _object({"job_id": _JOB}),
    WINDOWS: _object({"machine": _MACHINE}),
    START: _object({
        "machine": _MACHINE, "window": _WINDOW,
        "folder": {**_FOLDER, "description": "Absolute folder on this computer; a folder of its own is made inside. "
                                             "The user's last choice when omitted."},
        "description": {**_TEXT, "description": "What is shown and what has to be done with it."},
        "label": _LABEL, "overlay": {"type": "boolean"},
        "notice_seconds": {"type": "integer", "minimum": 0, "maximum": 120},
        "add_to_timeline": {"type": "boolean"}}, ("window",)),
    CONTROL: _object({
        "recording": _RECORDING, "operation": {"enum": ["pause", "resume", "snapshot", "describe", "stop"]},
        "text": {**_TEXT, "description": "The new description, only for describe."}}, ("operation",)),
    ADD: _object({
        "recording": {"type": "string", "minLength": 1, "maxLength": 128,
                      "description": "id of an ended or saved recording from capture.recording_status."},
        "folder": {**_FOLDER, "description": "Absolute folder of a recording made elsewhere or earlier; "
                                             "instead of recording."},
        "label": _LABEL, "description": {**_TEXT, "description": "Replaces the description of the recording."},
        "frame_gap": {"type": "integer", "minimum": 0,
                      "description": "Boundary between clips that takes the recording; the end when omitted."},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$",
                              "description": "timeline.revision of capture.recording_status; needed with frame_gap."},
    }, oneOf=[{"required": ["recording"]}, {"required": ["folder"]}],
        dependentRequired={"frame_gap": ["expected_revision"]}),
    STEPS: _object({
        "clip_id": {"type": "string", "minLength": 1, "maxLength": 200},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": STEP_PAGE}}, ("clip_id",)),
}


def action_recording_specs() -> tuple[ActionSpec, ...]:
    rows = (
        (STATUS, QT_TRANSLATE_NOOP("AgentActionRecording", "Состояние записей действий"),
         ActionRiskLevel.READ_ONLY, False,
         "Read recordings of user actions made into folders: machines that can be recorded (this computer and "
         "the names of the user's SSH configuration), the folder for new recordings, running and lately ended "
         "recordings (id, state, folder, window, machine, actions, frames, elapsed_ms, overlay_error), whether "
         "recording is allowed in the current program mode, and the timeline (frame count, clips with label and "
         "description, revision). With job_id also that job of a recording command, state first: running is not "
         "completion; completed carries result, failed carries error_code and error."),
        (WINDOWS, QT_TRANSLATE_NOOP("AgentActionRecording", "Прочитать окна компьютера для записи"),
         ActionRiskLevel.MEDIUM, True,
         "List the open windows of the machine to record: process, title, handle, minimized, rect. A machine "
         "reached by SSH gets a copy of the recorder into a folder of its own first; it needs Windows, Python "
         "3.11 or newer with numpy and a signed-in user. Nothing is recorded and no input is sent. Returns job_id: "
         "read capture.recording_status."),
        (START, QT_TRANSLATE_NOOP("AgentActionRecording", "Начать запись действий пользователя"),
         ActionRiskLevel.MEDIUM, True,
         "Start recording what a person does in one window, here or on another machine: every click, key press, "
         "wheel movement and typed text with pictures of the window before, at and after it. The person performs "
         "the actions; this command sends no input. The recorded screen shows a frame and a notice for the "
         "person (overlay, notice_seconds: the user's settings when omitted; 0 leaves the notice out). Typed characters "
         "are never written, but the pictures show whatever the window shows. The recording goes on until "
         "capture.control_action_recording stops it, even without Screph. add_to_timeline puts it on the timeline "
         "as one clip with this label and description when it ends; leave it out when you change the project "
         "meanwhile and use capture.add_action_recording afterwards. Returns job_id: read "
         "capture.recording_status until the recording runs. Only in the program mode for GUI automation."),
        (CONTROL, QT_TRANSLATE_NOOP("AgentActionRecording", "Управлять записью действий"),
         ActionRiskLevel.MEDIUM, True,
         "Pause, resume or stop a running recording, add a picture of the window now (snapshot), or change its "
         "description. stop returns when all pictures are saved. Returns job_id: read capture.recording_status."),
        (ADD, QT_TRANSLATE_NOOP("AgentActionRecording", "Добавить запись действий на таймлайн"),
         ActionRiskLevel.MEDIUM, True,
         "Put a finished recording on the media timeline as one clip with a label and a description for whoever "
         "works on it; one project-history step. The pictures are copied beside the project, the original folder "
         "stays. Refused for a running recording, a project without a folder, a busy timeline and a timeline of "
         "live recorded frames. Returns job_id: read capture.recording_status; its result has clip_id and the "
         "frame range. Then read capture.read_recorded_steps, remove needless pictures with "
         "capture.remove_frames and keep the text up to date with capture.edit_clip_text."),
        (STEPS, QT_TRANSLATE_NOOP("AgentActionRecording", "Прочитать шаги записи действий"),
         ActionRiskLevel.READ_ONLY, False,
         "Read the actions behind a clip that came from a recording, in the order of time: type, time, key or "
         "button, position on the recorded screen and the pictures of each step with their phase (before, action, "
         "after, snapshot), pointer inside the picture and current zero-based timeline frame_index; null when that "
         "frame was removed. Pages of up to 100 steps."),
    )
    return tuple(ActionSpec(kind=kind, competence=COMPETENCE, adapter_key=ADAPTER_KEY,
                            title=QCoreApplication.translate("AgentActionRecording", title), summary=summary,
                            risk_level=risk, permission_required=permission, input_schema=deepcopy(SCHEMAS[kind]))
                 for kind, title, risk, permission, summary in rows)


class ActionRecordingAgentAdapter(PlatformActionPreviewOwner):
    key = ADAPTER_KEY
    competence = COMPETENCE

    def __init__(self, main_window) -> None:
        self.main_window = main_window
        self._init_action_previews()

    # Owner access

    def _owner(self):
        workspace = getattr(self.main_window, "action_recording_workspace", None)
        if workspace is None:
            raise ValueError("recording_unavailable")
        return workspace.recordings

    def _timeline_revision(self) -> str:
        """The same revision that the other timeline commands expect and capture.inspect_timeline reads."""
        from .capture import timeline_observation

        binding = self.main_window.screen_capture_widget
        return timeline_observation(binding, binding.controller).get("revision", "")

    def action_is_available(self, spec) -> bool:
        """Starting belongs to the mode; what runs can always be read and stopped."""
        workspace = getattr(self.main_window, "action_recording_workspace", None)
        return workspace is not None and (spec.kind not in {WINDOWS, START} or not workspace.recordings.blocker())

    # Preview owner hooks

    def _preview_scope(self, request, spec):
        owner = self._owner()
        scope = {"kind": spec.kind, "payload": dict(request.input_payload), "blocker": owner.blocker()}
        if spec.kind == ADD:
            scope["timeline"] = scope_digest(owner._source())
        return scope

    def _preview_action(self, request, spec):
        payload = dict(request.input_payload)
        if spec.risk_level == ActionRiskLevel.READ_ONLY:
            return self._read(spec, payload)
        try:
            preview = self._plan(spec, payload)
        except (RuntimeError, ValueError, OSError) as error:
            return self._blocked(spec, error)
        return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                            preview_payload=preview, requires_confirmation=True, message=spec.title)

    def _apply_action(self, request, spec):
        payload = dict(request.input_payload)
        if spec.risk_level == ActionRiskLevel.READ_ONLY:
            return self._read(spec, payload)
        try:
            self._plan(spec, payload)
            job = self._run(spec, payload)
        except (RuntimeError, ValueError, OSError) as error:
            return self._blocked(spec, error)
        return self._applied(spec, {"job_id": job["job_id"], "state": job["state"], "next":
                                    "Read capture.recording_status with this job_id until its state is terminal."},
                             QCoreApplication.translate("AgentActionRecording", "Команда записи выполняется."))

    # Commands

    def _plan(self, spec, payload) -> dict:
        """What the command will do, or the reason why it cannot."""
        from screen_selector.capture.application.folder_recordings import FolderRecordingError

        owner = self._owner()
        if spec.kind in {WINDOWS, START}:
            if blocker := owner.blocker():
                raise FolderRecordingError(blocker)
            preview = {"machine": payload.get("machine") or {"kind": "local"}}
            if spec.kind == START:
                preview.update(window=payload["window"], folder=payload.get("folder") or str(owner.default_folder()),
                               description=payload.get("description", ""),
                               add_to_timeline=bool(payload.get("add_to_timeline")))
            return preview
        if spec.kind == CONTROL:
            if payload["operation"] == "describe" and "text" not in payload:  # nothing would change
                raise ValueError("description_required")
            return {"operation": payload["operation"], "recording": payload.get("recording", "")}
        from screen_selector.capture.application.recording_clip import read_recording

        if "frame_gap" in payload and payload.get("expected_revision") != self._timeline_revision():
            raise ValueError("stale_capture_source")
        recording = read_recording(self._ended_folder(payload))
        return {"folder": str(recording.folder), "frame_count": len(recording.frames), "actions": recording.actions,
                "label": payload.get("label") or recording.label,
                "description": payload.get("description", recording.description),
                "frame_gap": payload.get("frame_gap")}

    def _ended_folder(self, payload) -> str:
        """Paths are hidden from models: an ended recording is named by its id."""
        if "folder" in payload:
            return payload["folder"]
        owner = self._owner()
        folder = next((row["folder"] for rows in (owner.recordings, owner.saved) for row in rows()
                       if row["id"] == payload["recording"]), "")
        if not folder:
            raise ValueError("no_recording")
        return folder

    def _run(self, spec, payload) -> dict:
        owner = self._owner()
        if spec.kind == WINDOWS:
            return owner.list_windows(payload.get("machine"))
        if spec.kind == START:
            return owner.start(
                machine=payload.get("machine"), window=payload["window"], folder=payload.get("folder", ""),
                description=payload.get("description", ""), label=payload.get("label", ""),
                overlay=payload.get("overlay"), notice_seconds=payload.get("notice_seconds"),
                to_timeline=bool(payload.get("add_to_timeline")))
        if spec.kind == CONTROL:
            return owner.command(payload.get("recording", ""), payload["operation"], text=payload.get("text", ""))
        return owner.add_to_timeline(self._ended_folder(payload), label=payload.get("label", ""),
                                     description=payload.get("description"), frame_gap=payload.get("frame_gap"))

    def cancel_owned_recording_job(self, job_id: str) -> None:
        """The task ended. Its recording goes on: a person may be in the middle of it."""

    # Reading

    def _read(self, spec, payload):
        try:
            output = (self.status(payload.get("job_id")) if spec.kind == STATUS
                      else self.steps(payload["clip_id"], payload.get("offset", 0), payload.get("limit", STEP_PAGE)))
        except (RuntimeError, ValueError, OSError) as error:
            return self._blocked(spec, error)
        return self._applied(spec, output, QCoreApplication.translate("AgentActionRecording", "Записи прочитаны."))

    def status(self, job_id=None) -> dict:
        owner = self._owner()
        job = owner.job(job_id) if job_id else None
        if job_id and job is None:
            raise ValueError("recording_job_unknown")
        project, manager = owner._project_folder(), owner._capture.model.frame_manager
        return {
            **(job or {}),
            "blocker": owner.blocker(), "machines": owner.machines(), "default_folder": str(owner.default_folder()),
            "recordings": owner.read_now(), "saved_recordings": owner.saved(),
            "project_folder": str(project) if project else "",
            "timeline": {"revision": self._timeline_revision(), "frame_count": manager.get_frame_count(), "clips": [
                {name: clip[name] for name in ("clip_id", "label", "description", "start_frame", "end_frame")}
                for clip in manager.get_timeline_media_clips()]},
        }

    def steps(self, clip_id: str, offset: int, limit: int) -> dict:
        result = self._owner().clip_steps(clip_id)
        steps = result.pop("steps")
        return {**result, "step_count": len(steps), "offset": offset, "steps": steps[offset:offset + limit],
                "next_offset": offset + limit if offset + limit < len(steps) else None}

    # Results

    def _applied(self, spec, output, message):
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                            output_payload=output, message=message)

    def _blocked(self, spec, error):
        from screen_selector.capture.application.folder_recordings import error_row

        row = error_row(error)
        return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                    code="agent.capture." + row["error_code"].removeprefix("capture_"),
                                    message=row["error"], details={"reason": row["details"]})
