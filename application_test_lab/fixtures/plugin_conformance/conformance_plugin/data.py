"""Reviewed data operations, confined to explicit disposable owner identities."""
from .common import Unavailable, ownership, reject


def install_data(panel, port, offered):
    state = {}

    def action(name, callback, service, negative=False):
        panel.action(name, callback, page="Negative" if negative else "Data ports", available=service in offered)

    def selector_owned():
        marker = ownership()
        service = port("selector.commands")
        if not marker.get("project_id") or service.snapshot()["project_id"] != marker["project_id"]:
            raise Unavailable("owned_disposable_project_not_bound")
        captured = port("selector.authoring").capture()
        if captured["sha256"] != marker["source_rgba_sha256"]:
            raise Unavailable("owned_disposable_image_not_open")
        return service

    def query():
        result = port("selector.commands").query({"name_contains": "Conformance owned rectangle"})
        state["query"] = result
        return result

    def query_ref():
        if "query" not in state:
            raise Unavailable("query_owned_rectangles_first")
        return state["query"]["query_ref"]

    def command_preview():
        service = selector_owned()
        result = query()
        if not result["total_count"]:
            raise Unavailable("apply_owned_region_first")
        preview = service.prepare(result["query_ref"], "rename", {"mode": "replace", "text": "Conformance owned rectangle renamed"})
        state["command_token"], state["command_consumed"] = preview["token"], False
        return preview

    def command_apply():
        service = selector_owned()
        if "command_token" not in state:
            raise Unavailable("preview_command_first")
        result = service.apply(state["command_token"])
        state["command_consumed"] = True
        return result

    def command_discard():
        service = selector_owned()
        if "command_token" not in state:
            raise Unavailable("preview_command_first")
        service.discard(state["command_token"])
        state["command_consumed"] = True
        return {"discarded": True}

    def command_reuse():
        service = selector_owned()
        if not state.get("command_consumed"):
            raise Unavailable("consume_command_token_first")
        return reject(lambda: service.apply(state["command_token"]))

    for name, callback in (("SelectorQuery", query),
            ("SelectorQueryPage", lambda: port("selector.commands").read_query_page(query_ref())),
            ("SelectorInspect", lambda: port("selector.commands").inspect_objects({"object_kind": "all"})),
            ("SelectorPreviewRename", command_preview), ("SelectorApply", command_apply),
            ("SelectorDiscard", command_discard), ("SelectorReuseToken", command_reuse)):
        action(name, callback, "selector.commands", name == "SelectorReuseToken")

    def capture_owned():
        service = port("capture.workspace")
        before = service.snapshot()
        expected = ownership().get("bindings", {}).get("capture_timeline_id")
        if not expected or before["source"]["timeline_id"] != expected:
            raise Unavailable("owned_capture_timeline_not_bound")
        return service, before

    def capture_preview():
        service, before = capture_owned()
        if before["frame_count"] < 1:
            raise Unavailable("owned_capture_timeline_is_empty")
        state.setdefault("capture_before", before["selections"])
        payload = {"selections": [{"selection_id": "conformance-one-frame", "start_frame": 0, "end_frame": 0,
                                   "source": "plugin", "label": "Conformance", "tags": [], "note": ""}],
                   "active_selection_id": "conformance-one-frame"}
        result = service.preview_selection(payload, expected_revision=before["revision"])
        state["capture_token"], state["capture_consumed"] = result["token"], False
        return result

    def capture_apply():
        service, _before = capture_owned()
        if "capture_token" not in state:
            raise Unavailable("preview_capture_selection_first")
        result = service.apply_selection(state["capture_token"])
        state["capture_consumed"] = True
        return result

    def capture_discard():
        service, _before = capture_owned()
        if "capture_token" not in state:
            raise Unavailable("preview_capture_selection_first")
        service.discard(state["capture_token"])
        state["capture_consumed"] = True
        return {"discarded": True}

    def capture_reuse():
        service, _before = capture_owned()
        if not state.get("capture_consumed"):
            raise Unavailable("consume_capture_token_first")
        return reject(lambda: service.apply_selection(state["capture_token"]))

    def capture_restore():
        service, before = capture_owned()
        if "capture_before" not in state:
            raise Unavailable("preview_capture_selection_first")
        result = service.preview_selection(state["capture_before"], expected_revision=before["revision"])
        return service.apply_selection(result["token"])

    for name, callback in (("CapturePreview", capture_preview), ("CaptureApply", capture_apply),
            ("CaptureDiscard", capture_discard), ("CaptureReuseToken", capture_reuse), ("CaptureRestore", capture_restore)):
        action(name, callback, "capture.workspace", name == "CaptureReuseToken")

    def learning_owned():
        service = port("learning.workspace")
        try:
            before = service.snapshot()
        except ValueError as error:
            if str(error) == "learning_dataset_unavailable":
                raise Unavailable(str(error)) from error
            raise
        expected = ownership().get("bindings", {}).get("learning_draft_id")
        if not expected or before["draft_id"] != expected:
            raise Unavailable("owned_learning_dataset_not_bound")
        rows = service.samples(limit=1)["samples"]
        if not rows:
            raise Unavailable("owned_learning_dataset_is_empty")
        state.setdefault("learning_before", rows[0])
        return service, before, rows[0]

    def learning_preview(operation):
        service, before, sample = learning_owned()
        value = True if operation == "excluded" else "needs_review"
        if operation == "label":
            classes = service.classes()["classes"]
            if "label_id" not in sample["state"] or not classes:
                raise Unavailable("classification_label_capability_unavailable")
            value = classes[0]["class_id"]
        result = service.preview_change(operation, {"sample_ids": [sample["sample_id"]], "value": value}, expected_revision=before["revision"])
        state["learning_token"], state["learning_consumed"] = result["token"], False
        return result

    def learning_apply():
        service, _before, _sample = learning_owned()
        if "learning_token" not in state:
            raise Unavailable("preview_learning_change_first")
        result = service.apply_change(state["learning_token"])
        state["learning_consumed"] = True
        return result

    def learning_discard():
        service, _before, _sample = learning_owned()
        if "learning_token" not in state:
            raise Unavailable("preview_learning_change_first")
        service.discard(state["learning_token"])
        state["learning_consumed"] = True
        return {"discarded": True}

    def learning_reuse():
        service, _before, _sample = learning_owned()
        if not state.get("learning_consumed"):
            raise Unavailable("consume_learning_token_first")
        return reject(lambda: service.apply_change(state["learning_token"]))

    def learning_restore():
        service, _before, _sample = learning_owned()
        sample = state.get("learning_before")
        if sample is None:
            raise Unavailable("preview_learning_change_first")
        receipts = []
        for operation, key in (("excluded", "excluded"), ("review", "review_state"), ("label", "label_id")):
            if key not in sample["state"]:
                continue
            preview = service.preview_change(operation, {"sample_ids": [sample["sample_id"]], "value": sample["state"][key]},
                                             expected_revision=service.snapshot()["revision"])
            receipts.append(service.apply_change(preview["token"]))
        return {"restored": receipts}

    for name, callback in (("LearningPreviewExcluded", lambda: learning_preview("excluded")),
            ("LearningPreviewReview", lambda: learning_preview("review")), ("LearningPreviewLabel", lambda: learning_preview("label")),
            ("LearningApply", learning_apply), ("LearningDiscard", learning_discard),
            ("LearningReuseToken", learning_reuse), ("LearningRestore", learning_restore)):
        action(name, callback, "learning.workspace", name == "LearningReuseToken")

    def runtime_unknown():
        service = port("runtime.workspace")
        before = service.snapshot()
        if before["session"] is None:
            raise Unavailable("runtime_session_unavailable")
        # This deliberately unknown ID can never reach a backend capability.
        return reject(lambda: service.submit_action("conformance.absent", {}, expected_revision=before["revision"]))

    action("RuntimeUnknownAction", runtime_unknown, "runtime.workspace", True)

    def runtime_owned():
        ownership()
        service = port("runtime.workspace")
        before = service.snapshot()
        target = before.get("target") or {}
        if target.get("target_id") != "lab.plugin_conformance" or before.get("session") is None:
            raise Unavailable("harmless_lab_runtime_target_required")
        return service, before

    def runtime_increment():
        service, before = runtime_owned()
        state["runtime_old_revision"] = before["revision"]
        return service.submit_action("increment", {}, expected_revision=before["revision"])

    def runtime_stale():
        service, _before = runtime_owned()
        if "runtime_old_revision" not in state:
            raise Unavailable("increment_runtime_counter_first")
        return reject(lambda: service.submit_action("increment", {}, expected_revision=state["runtime_old_revision"]))

    action("RuntimeIncrement", runtime_increment, "runtime.workspace")
    action("RuntimeStale", runtime_stale, "runtime.workspace", True)
