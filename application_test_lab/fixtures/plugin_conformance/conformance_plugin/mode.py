from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel
from mode_plugins.api import PlatformSpec, PluginSpec, ProcessingPolicy
from .common import PLUGIN_ID, ProbePanel, ROOT, Unavailable, reject


def install(host):
    panel = ProbePanel(host, "mode")
    host.add_widget(panel, slot="cv.workspace")
    header = QLabel("Conformance · disposable project only", host.parent)
    header.setObjectName("conformanceModeHeader")
    host.add_widget(header, slot="cv.header")
    action = QAction("Conformance: increment", host.parent)
    action.setObjectName("conformanceModeMenuIncrement")
    action.triggered.connect(lambda: panel.invoke("MenuIncrement", panel.increment))
    host.add_action(action, slot="shell.file")
    services = host.describe()["services"]
    ports, state = {}, {}

    def port(name):
        if name not in services:
            raise Unavailable("host_does_not_offer:" + name)
        if name not in ports:
            ports[name] = host.service(name)
        return ports[name]

    def owned():
        return panel.require_project(port("project.target"))

    def image_snapshot():
        try:
            frame = host.image_snapshot()
        except ValueError as error:
            raise Unavailable("source_image_unavailable:" + str(error)) from error
        return {"source_ref": frame.source_ref, "source_revision": frame.source_revision,
                "rect": frame.rect, "shape": list(frame.image.shape),
                "readonly": not frame.image.flags.writeable}

    def capture():
        marker = owned()
        frame = port("selector.authoring").capture()
        if frame["sha256"] != marker["source_rgba_sha256"]:
            raise Unavailable("owned_disposable_image_not_open")
        state["frame"] = frame
        return {key: frame[key] for key in ("snapshot_id", "project_id", "width", "height", "sha256", "coordinates")}

    def frame():
        owned()
        if "frame" not in state:
            raise Unavailable("capture_owned_image_first")
        if not port("selector.authoring").is_current(state["frame"]["snapshot_id"]):
            raise Unavailable("capture_is_stale")
        return state["frame"]

    def preview_regions():
        captured = frame()
        types = {row["type_id"] for row in captured.get("markup_catalog", {}).get("types", ())}
        if ("REGION" not in types or "element" not in captured.get("purposes", ())
                or "rect" not in captured.get("shapes", ())):
            raise Unavailable("source_catalog_does_not_offer_rectangular_region")
        proposal = [{"name": "Conformance owned rectangle", "purpose": "element", "shape": "rect",
                     "markup_type": "REGION", "box": [2, 3, 12, 10]}]
        preview = port("selector.authoring").preview_regions(captured["snapshot_id"], proposal)
        state["region_token"] = preview["token"]
        state["region_consumed"] = False
        return preview

    def token(name):
        if name not in state:
            raise Unavailable("preview_first:" + name)
        return state[name]

    def apply_regions():
        frame()
        result = port("selector.authoring").apply_regions(token("region_token"))
        state["region_consumed"] = True
        return result

    def discard_regions():
        owned()
        port("selector.authoring").discard(token("region_token"))
        state["region_consumed"] = True
        return {"discarded": True}

    def reuse_region_token():
        owned()
        previous = token("region_token")
        if not state.get("region_consumed"):
            raise Unavailable("consume_or_discard_region_token_first")
        return reject(lambda: port("selector.authoring").apply_regions(previous))

    def invalid_regions():
        captured = frame()
        types = {row["type_id"] for row in captured.get("markup_catalog", {}).get("types", ())}
        if "REGION" not in types:
            raise Unavailable("source_catalog_does_not_offer_region")
        return reject(lambda: port("selector.authoring").preview_regions(captured["snapshot_id"],
                      [{"name": "invalid", "purpose": "element", "shape": "rect", "markup_type": "REGION", "box": [0, 0, -1, 2]}]))

    def cv_read():
        cv = port("cv.authoring")
        return {"catalog": [row["step_type"] for row in cv.catalog()], "pipeline": cv.pipeline()}

    def cv_preview():
        owned()
        capture()  # Author mutation only for the emitted, known pixel fixture.
        cv = port("cv.authoring")
        operation = next((row for row in cv.catalog() if row["step_type"] == "canny"), None)
        if operation is None:
            raise Unavailable("cv_catalog_does_not_offer_canny")
        params = {row["name"]: row["default"] for row in operation["parameters"]}
        preview = cv.preview_pipeline({"steps": [{"id": "conformance-edges", "type": operation["step_type"], "params": params}]})
        state["cv_token"] = preview["token"]
        state["cv_consumed"] = False
        state["cv_applied"] = None
        return preview

    def cv_apply():
        owned()
        capture()
        result = port("cv.authoring").apply_pipeline(token("cv_token"))
        state["cv_consumed"] = True
        state["cv_applied"] = result["pipeline"]
        return result

    def cv_discard():
        owned()
        port("cv.authoring").discard(token("cv_token"))
        state["cv_consumed"] = True
        return {"discarded": True}

    def cv_reuse():
        owned()
        previous = token("cv_token")
        if not state.get("cv_consumed"):
            raise Unavailable("consume_or_discard_cv_token_first")
        return reject(lambda: port("cv.authoring").apply_pipeline(previous))

    def cv_invalid():
        owned()
        return reject(lambda: port("cv.authoring").preview_pipeline(
            {"steps": [{"id": "forbidden", "type": "conformance.absent", "params": {}}]}))

    def publish():
        marker = owned()
        capture()
        cv = port("cv.authoring")
        if state.get("cv_applied") is None or cv.pipeline() != state["cv_applied"]:
            raise Unavailable("apply_owned_cv_draft_before_publication")
        state.setdefault("publish_name", "Conformance " + marker["fixture_id"][:8] + "-" + token("cv_token")[:8])
        result = cv.publish_pipeline(state["publish_name"], overwrite=False)
        state["published"] = True
        return result

    def publish_again():
        owned()
        if not state.get("published"):
            raise Unavailable("publish_successfully_first")
        return reject(publish)

    def target_read():
        target = port("project.target")
        return {"location": target.location(), "project_id": target.project_identity(),
                "current": target.current(), "description": target.describe()}

    def target_select():
        owned()
        target = port("project.target")
        state.setdefault("target_before", target.current())
        return target.select({"platform_id": "lab.conformance.secondary"})

    def target_restore():
        owned()
        if "target_before" not in state:
            raise Unavailable("select_target_first")
        return port("project.target").select(state["target_before"])

    def target_invalid():
        owned()
        return reject(lambda: port("project.target").select({"platform_id": "conformance.absent"}))

    def target_prepare():
        owned()
        return port("project.target").prepare()

    def target_open_code():
        owned()
        return port("project.target").open_code()

    def open_package():
        owned()
        return port("project.target").open_package(str(ROOT / "package"))

    panel.action("ImageSnapshot", image_snapshot)
    for service, rows in (
        ("selector.authoring", (("Capture", capture), ("PreviewRegions", preview_regions),
            ("ApplyRegions", apply_regions), ("DiscardRegions", discard_regions),
            ("ReuseRegionToken", reuse_region_token), ("InvalidRegions", invalid_regions))),
        ("cv.authoring", (("CVRead", cv_read), ("CVPreview", cv_preview), ("CVApply", cv_apply),
            ("CVDiscard", cv_discard), ("CVReuseToken", cv_reuse), ("CVInvalid", cv_invalid),
            ("CVPublish", publish), ("CVPublishAgain", publish_again))),
        ("project.target", (("TargetRead", target_read), ("TargetSelect", target_select),
            ("TargetInvalid", target_invalid), ("TargetRestore", target_restore), ("TargetPrepare", target_prepare),
            ("TargetOpenCode", target_open_code), ("TargetOpenPackage", open_package))),
    ):
        for name, callback in rows:
            panel.action(name, callback, available=service in services,
                         page="Negative" if name in {"ReuseRegionToken", "InvalidRegions", "CVReuseToken", "CVInvalid", "CVPublishAgain", "TargetInvalid"} else "Data")
    return panel.handle


def plugin():
    return PluginSpec(id=PLUGIN_ID, mode="gui_automation", context="lab_conformance",
        title="Проверка публичных интерфейсов", install=install,
        policy=ProcessingPolicy(allowed_steps=frozenset({"canny", "adaptive_threshold"}),
            hidden_surfaces=frozenset({"cv.automatic", "cv.secondary"}), allow_temporal_structure=False),
        platforms=(PlatformSpec("lab.conformance.primary", "Primary disposable target", "Conformance fixture", project_consumer="internal"),
                   PlatformSpec("lab.conformance.secondary", "Secondary disposable target", "Conformance fixture", project_consumer="internal")),
        default_platform="lab.conformance.primary")
