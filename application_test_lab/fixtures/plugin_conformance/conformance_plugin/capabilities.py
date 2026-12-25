"""Optional live host capabilities; absence is a visible unavailable receipt."""
from pathlib import Path
from PySide6.QtWidgets import QComboBox
from .common import ROOT, Unavailable, ownership, reject


def install_capabilities(panel):
    host = panel.host
    offered = host.describe().get("services", ())
    ports, state = {}, {}

    def port(name):
        if name not in offered:
            raise Unavailable("host_does_not_offer:" + name)
        if name not in ports:
            ports[name] = host.service(name)
        return ports[name]

    def action(name, callback, service, *, negative=False):
        panel.action(name, callback, page="Negative" if negative else "Ports", available=service in offered)

    def preferences_read():
        service = port("plugin.preferences")
        value = service.snapshot()
        state.setdefault("preferences_before", value["values"])
        return {"description": service.describe(), **value}

    def preferences_write():
        marker = ownership()
        service = port("plugin.preferences")
        before = service.snapshot()
        state.setdefault("preferences_before", before["values"])
        state["preferences_old_revision"] = before["revision"]
        values = {**before["values"], "conformance_fixture_id": marker["fixture_id"],
                  "conformance_counter": int(before["values"].get("conformance_counter", 0)) + 1}
        return service.replace(values, expected_revision=before["revision"])

    def preferences_stale():
        if "preferences_old_revision" not in state:
            raise Unavailable("write_preferences_first")
        return reject(lambda: port("plugin.preferences").replace({}, expected_revision=state["preferences_old_revision"]))

    def preferences_restore():
        if "preferences_before" not in state:
            raise Unavailable("read_preferences_first")
        service = port("plugin.preferences")
        return service.replace(state["preferences_before"], expected_revision=service.snapshot()["revision"])

    for name, callback in (("PreferencesRead", preferences_read), ("PreferencesWrite", preferences_write),
                           ("PreferencesStale", preferences_stale), ("PreferencesRestore", preferences_restore)):
        action(name, callback, "plugin.preferences", negative=name == "PreferencesStale")

    def appearance_read():
        service = port("settings.appearance")
        return {"description": service.describe(), **service.snapshot()}

    action("AppearanceRead", appearance_read, "settings.appearance")

    def agent_read():
        service = port("agent.workspace")
        return {"description": service.describe(), **service.snapshot()}

    def agent_stage():
        service = port("agent.workspace")
        before = service.snapshot()
        return service.stage_task("Conformance: this is an explicit draft; do not send or execute it.",
                                  expected_draft_revision=before["draft_revision"])

    def agent_stale():
        service = port("agent.workspace")
        before = service.snapshot()
        return reject(lambda: service.stage_task("must not appear", expected_draft_revision=before["draft_revision"] + 1))

    for name, callback in (("AgentRead", agent_read), ("AgentStage", agent_stage), ("AgentStale", agent_stale)):
        action(name, callback, "agent.workspace", negative=name == "AgentStale")

    # The owner enumerates finite presentation capabilities. A fixture never
    # asks for settings/account surfaces or arbitrary QWidget discovery.
    surface = QComboBox(panel)
    surface.setObjectName(panel.prefix + "Surface")
    panel.page("Ports").addWidget(surface, 0, 0, 1, 2)

    def ui_catalog():
        value = port("ui.workspace").catalog()
        previous = surface.currentData()
        surface.clear()
        for row in value["surfaces"]:
            if not any(word in row["id"].lower() for word in ("settings", "account", "auth")):
                surface.addItem(row["title"], row["id"])
        found = surface.findData(previous)
        if found < 0:
            editable = next((row["id"] for row in value["surfaces"] if row["title_editable"] and surface.findData(row["id"]) >= 0), None)
            found = surface.findData(editable)
        if found >= 0:
            surface.setCurrentIndex(found)
        return value

    def selected_surface():
        service = port("ui.workspace")
        catalog = service.catalog()
        selected = surface.currentData()
        if not selected:
            raise Unavailable("read_ui_catalog_and_choose_surface_first")
        row = next((row for row in catalog["surfaces"] if row["id"] == selected), None)
        if row is None:
            raise Unavailable("surface_no_longer_available")
        return service, catalog, row

    def ui_hide():
        service, catalog, row = selected_surface()
        return service.set_surface(row["id"], expected_revision=catalog["revision"], visible=False)

    def ui_rename():
        service, catalog, row = selected_surface()
        if not row["title_editable"]:
            raise Unavailable("surface_title_is_readonly")
        return service.set_surface(row["id"], expected_revision=catalog["revision"], title="Conformance reviewed title")

    def ui_reset():
        service, catalog, row = selected_surface()
        return service.reset_surface(row["id"], expected_revision=catalog["revision"])

    def ui_stale():
        service, catalog, row = selected_surface()
        return reject(lambda: service.set_surface(row["id"], expected_revision=catalog["revision"] - 1, visible=False))

    def ui_unknown_action():
        service = port("ui.workspace")
        return reject(lambda: service.invoke_action("conformance.absent", expected_revision=service.catalog()["revision"]))

    def ui_action():
        service = port("ui.workspace")
        catalog = service.catalog()
        safe = {"selector.toggle_tools", "selector.toggle_inspector", "selector.toggle_image_work",
                "code.toggle_agent", "runtime.refresh"}
        action_row = next((row for row in catalog["actions"] if row["id"] in safe and row["enabled"] and row.get("visible", True)), None)
        if action_row is None:
            raise Unavailable("no_fixture_allowlisted_action_available")
        return {"action_id": action_row["id"], **service.invoke_action(action_row["id"], expected_revision=catalog["revision"])}

    for name, callback in (("UiCatalog", ui_catalog), ("UiHide", ui_hide), ("UiRename", ui_rename),
                           ("UiReset", ui_reset), ("UiStale", ui_stale), ("UiUnknownAction", ui_unknown_action), ("UiAction", ui_action)):
        action(name, callback, "ui.workspace", negative=name in {"UiStale", "UiUnknownAction"})

    def documents():
        workspace = port("code.workspace")
        workspace_state = panel.require_code(workspace)
        rows = port("code.documents").documents()
        exact = next((row for row in workspace_state.get("documents", ())
                      if row.get("path") and Path(row["path"]).resolve() == ROOT / "workspace" / "probe.txt"), None)
        probe = next((row for row in rows if exact and row["document_id"] == exact["document_id"]), None)
        if probe is None:
            raise Unavailable("open_owned_probe_first")
        if probe["read_only"]:
            raise Unavailable("owned_probe_is_readonly")
        state["document"] = probe
        return {"description": port("code.documents").describe(), "documents": rows}

    def document():
        documents()
        return state["document"]

    def remember_pending(receipt):
        if receipt.get("state") == "pending":
            state["document_operation"] = receipt["operation_ref"]
        return receipt

    def document_read():
        row = document()
        return remember_pending(port("code.documents").read(row["document_id"], expected_revision=row["revision"]))

    def document_preview():
        row = document()
        preview = port("code.documents").preview_replace(row["document_id"], "Conformance reviewed replacement.\n", expected_revision=row["revision"])
        state["document_preview"] = preview["preview_token"]
        state["document_preview_consumed"] = False
        return preview

    def document_apply():
        panel.require_code(port("code.workspace"))
        if "document_preview" not in state:
            raise Unavailable("preview_document_first")
        result = remember_pending(port("code.documents").apply_replace(state["document_preview"]))
        state["document_preview_consumed"] = True
        return result

    def document_discard():
        if "document_preview" not in state:
            raise Unavailable("preview_document_first")
        port("code.documents").discard_preview(state["document_preview"])
        state["document_preview_consumed"] = True
        return {"discarded": True}

    def document_save():
        row = document()
        return remember_pending(port("code.documents").save(row["document_id"], expected_revision=row["revision"]))

    def document_status():
        if "document_operation" not in state:
            raise Unavailable("start_document_operation_first")
        return port("code.documents").operation_status(state["document_operation"])

    def document_cancel():
        if "document_operation" not in state:
            raise Unavailable("start_document_operation_first")
        return port("code.documents").cancel(state["document_operation"])

    def document_reuse():
        panel.require_code(port("code.workspace"))
        if not state.get("document_preview_consumed"):
            raise Unavailable("consume_document_preview_first")
        return reject(lambda: port("code.documents").apply_replace(state["document_preview"]))

    def document_stale():
        row = document()
        return reject(lambda: port("code.documents").read(row["document_id"], expected_revision=str(row["revision"]) + ":stale"))

    for name, callback in (("Documents", documents), ("DocumentRead", document_read), ("DocumentPreview", document_preview),
                           ("DocumentApply", document_apply), ("DocumentDiscard", document_discard),
                           ("DocumentSave", document_save), ("DocumentStatus", document_status), ("DocumentCancel", document_cancel),
                           ("DocumentReusePreview", document_reuse), ("DocumentStale", document_stale)):
        action(name, callback, "code.documents", negative=name in {"DocumentReusePreview", "DocumentStale"})

    # Data-port reads are safe without creating/training/running anything.
    def data_read(service):
        try:
            return port(service).snapshot()
        except ValueError as error:
            if str(error) in {"learning_dataset_unavailable", "selector_project_unavailable"}:
                raise Unavailable(str(error)) from error
            raise

    for name, service in (("SelectorRead", "selector.commands"), ("CaptureRead", "capture.workspace"),
                          ("LearningRead", "learning.workspace"), ("RuntimeRead", "runtime.workspace")):
        action(name, lambda service=service: data_read(service), service)
    action("RuntimeActions", lambda: port("runtime.workspace").actions(), "runtime.workspace")
    action("LearningClasses", lambda: port("learning.workspace").classes(), "learning.workspace")
    action("LearningSamples", lambda: port("learning.workspace").samples(limit=5), "learning.workspace")
    panel.capability_ports = ports  # Fixture-owned references for retained drain.
    from .data import install_data
    install_data(panel, port, offered)
