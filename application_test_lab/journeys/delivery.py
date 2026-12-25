"""Revision qualification through actual project delivery and Final Code execution."""

from dataclasses import replace
import hashlib
import json

import cv2
import numpy as np
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton

from . import cv


def save_delivery(ex, folder, name="revision"):
    from screen_selector.selector.application.project_save_flow_service import save_with_current_profile
    from .save_context import preserve_save_context
    preserve_save_context(ex)
    handler = ex.selector.action_handler
    original = handler.get_save_profile()
    ex.defer(handler.set_save_profile, original, persist_user_settings=False)
    profile = replace(original, open_code_tool_after_save=False,
        result_project=replace(original.result_project,
            python_environment=replace(original.result_project.python_environment,
                enabled=False, allow_network=False, sync_dependencies=False)))
    handler.set_save_profile(profile, persist_user_settings=False)
    ex.panel.findChild(QAbstractButton, "CVDeliveryCode").click()
    descriptor = folder / f"{name}.json"
    with ex.performance.measure("project.save_delivery"):
        if not save_with_current_profile(handler, default_project_dir=str(folder.parent), default_project_name=name,
                                        destination=(str(folder), name, str(descriptor))):
            raise RuntimeError("Saving CV delivery failed")
    return descriptor


def revision_runtime(ex):
    from screen_selector.cv.code_export import capture_project_subjects, generate_bundle
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from ..authoring_cycle.runtime import RuntimeSearchSession
    from ..runtime_cleanup import register_runtime_cleanup
    yield from cv.configure(ex)
    image = cv.source(ex)
    painter = QPainter(image)
    painter.fillRect(25, 30, 90, 100, QColor(43, 43, 43))
    painter.end()
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    subject = ex.scene.add("ordinary", (10, 10, 620, 340), name="Revision probe")
    ex.scene.click(300, 170)
    yield ex.settle()
    folder = ex.output / "p"
    # CV intent must refer to an owner-published source. Save first, then reread
    # the selection instead of retaining the context from the unsaved Canvas.
    initial_descriptor = save_delivery(ex, folder)
    yield ex.settle()
    ex.scene.click(635, 350)
    yield ex.settle()
    ex.scene.click(300, 170)
    yield ex.settle()
    context = ex.panel.current_selection_context_token()
    source = ex.canvas.image_source
    properties = ex.scene.frame(subject).properties
    ex.check("CV rereads the published source reference", source.source_ref, context.source_ref,
             matches=bool(source.source_ref) and context.source_ref == source.source_ref
             and context.element_id == subject.id
             and properties.get("geometry_source_ref") == source.source_ref)
    ex.check("Authored region uses the published source digest", source.context.source_image_sha256,
             properties.get("geometry_source_sha256"),
             matches=bool(source.context.source_image_sha256)
             and properties.get("geometry_source_sha256") == source.context.source_image_sha256)
    # Keep the runtime probe's pixels attached to the source actually published.
    image = source.image.copy()
    ex.final_evidence["source_publication"] = {
        "descriptor": str(initial_descriptor), "source_ref": source.source_ref,
        "source_sha256": source.context.source_image_sha256, "selection_context": context.to_dict(),
    }
    evidence = []
    for revision, limits in enumerate(((5, 15), (220, 250)), 1):
        cv.set_thresholds(ex, *limits)
        yield ex.settle()
        runs = yield from cv.apply(ex, subject)
        mask = np.asarray(ex.panel.last_mask).copy()
        descriptor = save_delivery(ex, folder)
        package = ProjectPackageReader().read(str(descriptor))
        ex.check("Saved revision reopens", True, package.ok, matches=package.ok)
        subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
        exported = next(item for item in subjects if item.source_binding["run_id"] in runs)
        bundle = generate_bundle(exported)
        ex.check("Changed recipe has executable delivery", True, bundle.ready, matches=bundle.ready)
        module = f"cv_methods.{bundle.manifest['package_name']}.pipeline"
        for name, expected in bundle.files.items():
            ex.check("Delivered source agrees with the saved recipe", True,
                     (folder / "cv_methods" / bundle.manifest["package_name"] / name).read_bytes() == expected,
                     matches=(folder / "cv_methods" / bundle.manifest["package_name"] / name).read_bytes() == expected)
        image.save(str(folder / "input.png"))
        script = folder / "revision_probe.py"
        # This is a delivery-contract probe, not the image-to-agent authoring scenario.
        script.write_text(
            "from pathlib import Path\nimport importlib, json\nimport cv2\nimport numpy as np\n"
            "root = Path(__file__).resolve().parent\n"
            "image = cv2.imdecode(np.fromfile(root/'input.png', dtype=np.uint8), cv2.IMREAD_COLOR)\n"
            f"result = importlib.import_module({module!r}).run(image)\n"
            "ports = [p for p in result['ports'].values() if p['kind'] == 'mask']\n"
            "assert len(ports) == 1\n"
            "ok, data = cv2.imencode('.png', np.asarray(ports[0]['value']))\nassert ok\n"
            f"data.tofile(root/'mask-{revision}.png')\n"
            f"(root/'receipt-{revision}.json').write_text(json.dumps({{'revision': {revision}, 'module': {module!r}}}))\n",
            encoding="utf-8")
        digest = "sha256:"+hashlib.sha256(script.read_bytes()).hexdigest()
        runtime = RuntimeSearchSession(ex.selector, ex.context.python_executable, script, expected_digest=digest)
        register_runtime_cleanup(ex, runtime)
        ex.defer(runtime.close)
        runtime.open()
        yield ex.wait(runtime.ready, "Run and inspect opened the saved revision", 60)
        runtime.select_target()
        yield ex.settle()
        with ex.performance.measure("runtime.launch_to_receipt"):
            runtime.start()
            yield ex.wait(runtime.terminal, "Run and inspect finished this exact script revision", 60)
        actual = cv2.imdecode(np.fromfile(folder / f"mask-{revision}.png", dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        ex.check("Runtime reproduces the authored mask exactly", str(mask.shape), str(actual.shape),
                 matches=np.array_equal(mask, actual))
        evidence.append({"revision": revision, "run_ids": sorted(runs), "thresholds": list(limits),
                         "mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(), "runtime": runtime.evidence})
        yield ex.wait(runtime.cleanup_ready, "Run and inspect released this revision's execution", 35)
        runtime.close()
        yield ex.settle()
    ex.check("Second recipe really changed its result", "different mask digests", [e["mask_sha256"] for e in evidence],
             matches=evidence[0]["mask_sha256"] != evidence[1]["mask_sha256"])
    ex.final_evidence["revisions"] = evidence
