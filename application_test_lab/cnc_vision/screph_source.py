"""Author and publish a real Screph HSV mask through its existing UI owners."""
from hashlib import sha256
from pathlib import Path
import shutil
from types import SimpleNamespace

import numpy as np
from PySide6.QtGui import QImage

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from application_test_lab.guided_tour.recording import image_digest
from application_test_lab.journeys import cv
from application_test_lab.journeys.delivery import save_delivery


def publish_processing(ex, image_path, hsv, *, role=None, empty=False):
    """No image algorithm here: widgets author the production Color operation."""
    from screen_selector.cv.panel.constants import set_current_algo_mode
    from screen_selector.cv.code_export import capture_project_subjects, generate_bundle
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader

    reused=getattr(ex,'_cnc_processing_subject',None) if role else None
    if reused is None:
        yield from cv.configure(ex)
        ex.scene.suspend_voice_autostart()
        ex.selector.ensure_capture_ui(show=True)
        scope = OwnedPhotoCaptureScope(ex, audit_name="cnc_processing_capture")
        ex.navigation = SimpleNamespace(capture_scope=scope)
        imported = ex.output / "processing-input.png"
        shutil.copyfile(image_path, imported)
        scope.replace_photo(imported)
        ex.selector.screen_capture_widget.go_to_frame(0)
    else:
        imported=ex.output / 'processing-input.png'
    expected_image = QImage(str(imported))
    if expected_image.isNull():
        raise ValueError("CNC processing input is not an image")
    def ready():
        source = ex.canvas.image_source
        return source is not None and source.source_ref and source.frame_ref and image_digest(source.image) == image_digest(expected_image)
    yield ex.wait(ready, "Capture delivered the CNC image with source identity", 30)
    from .demo import begin, finish, draw
    if reused is None:
        yield from begin(ex, "source", ex.selector)
        width, height = expected_image.width(), expected_image.height()
        ex.scene.view.set_scale_factor(min(1.0, (ex.scene.view.width()-30)/width, (ex.scene.view.height()-30)/height))
        yield ex.settle()
        # Select the usable table surface, excluding the outer machine frame.
        bounds=(60,55,width-50,height-45) if role else (2,2,width-2,height-2)
        subject = yield from (draw(ex, bounds) if hasattr(ex, "recording") else cv.draw(ex, bounds))
        if role:ex._cnc_processing_subject=subject
    else:subject=reused
    if role=='work_area':
        from .presentation import methods
        yield from finish(ex)
        yield from methods(ex)
    # Keep only method navigation silent; explain values while entering them.
    if not role:
        yield from begin(ex, "processing", ex.selector)
    else:
        from .demo import parameter_setup
        yield from parameter_setup(ex,role)
    if hasattr(ex, "recording"):
        yield from ex.presentation.processing_method(ex.panel, "Color")
    else:
        set_current_algo_mode(ex.panel, "Color")
    yield ex.settle()
    if hasattr(ex,'recording'):
        # This chapter demonstrates explicit Apply. Do not launch a CV job for
        # each intermediate number while the narrated form is being filled.
        ex.panel.auto_recalculate_result_chk.setChecked(False)
        ex.panel.auto_apply_future_chk.setChecked(False)
    if role and hasattr(ex, 'recording'):
        from .presentation import cue_at,point
        target=ex.panel.method_params_editor.parameter_widget('h_min')
        yield from begin(ex,'cv_'+role,ex.selector,target=target)
    items=list(hsv.items())
    if role=='stock' and hasattr(ex,'recording'):
        # The utterance names the colour range first and morphology second.
        # Show both real controls within that utterance before the other bounds.
        order=('h_min','h_max','open_k')
        items=[(key,hsv[key]) for key in order]+[(key,value) for key,value in items if key not in order]
    for key, value in items:
        control = ex.panel.method_params_editor._widgets[key]
        control=control.primary_widget() if hasattr(control, "primary_widget") else control
        if role and hasattr(ex,'recording'):
            if role=='stock' and key=='open_k':
                yield from cue_at(ex,.55)
            if role=='work_area' and key in ('h_min','h_max'):
                # Full-range defaults need no edit, but their meaning is shown
                # during this same setup beat, before applying the operation.
                yield from cue_at(ex,0. if key=='h_min' else .45)
                yield from point(ex,control)
        if control.value()==value:continue
        if role:
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            from application_test_lab.ros_film.workflow_actions import NativeQtActions
            actions=ex.presentation if hasattr(ex,'recording') else NativeQtActions(ex)
            if hasattr(ex,'recording'):
                yield from actions.fill(control,value)
            else:
                yield from actions.click(control)
                yield from actions.key(control,Qt.Key_A,modifiers=Qt.ControlModifier)
                QTest.keyClicks(control,str(value))
                yield from actions.key(control,Qt.Key_Return)
                # Match the narrated numeric gesture's explicit focus-loss
                # commit, including the final field in the editor.
                yield from actions.key(control,Qt.Key_Tab)
        else:control.setValue(value)
    yield ex.settle()
    current_params=ex.panel.method_params_editor.get_params()
    ex.check('Authored parameters are committed: '+str(role),hsv,
             {key:current_params.get(key) for key in hsv},
             matches=all(current_params.get(key)==value for key,value in hsv.items()))
    if hasattr(ex, "recording"):
        ex.panel.auto_recalculate_result_chk.setChecked(False)
        ex.panel.auto_apply_future_chk.setChecked(False)
        yield ex.wait(lambda: not cv.jobs(ex).is_running and ex.panel.apply_now_btn.isEnabled(),
                      "Screph processing is ready", 25)
        previous_runs = cv.run_ids(ex, subject)
        yield from ex.presentation.click(ex.panel.apply_now_btn)
        yield ex.wait(lambda: bool(cv.run_ids(ex, subject)-previous_runs), "Applied mask saved", 25)
        yield ex.wait(lambda: not cv.jobs(ex).is_running, "Processing worker drained", 25)
        runs = cv.run_ids(ex, subject)-previous_runs
    else:
        runs = yield from cv.apply(ex, subject)
    mask = np.asarray(ex.panel.last_mask).copy()
    ex.check("Screph mask content: "+str(role),not empty,bool(mask.any()),matches=bool(mask.any())!=empty)
    name="cnc-processing"+('-'+role if role else '')
    # Present the current result before delivery changes the project context.
    # Saving is preparation, not another operator action in the daily film.
    from .screenshots import capture
    yield from finish(ex)
    if hasattr(ex,'recording'):
        from .presentation import show
        if role not in ('stock','fixture'):
            yield from show(ex,'cv_'+role+'_result',ex.selector,[ex.panel.preview])
    capture(ex,ex.selector,ex.output/(name+'.png'))
    if role in ('stock','fixture'):
        from application_test_lab.ros_film.workflow_actions import NativeQtActions
        from shiboken6 import isValid
        actions=ex.presentation if hasattr(ex,'recording') else NativeQtActions(ex)
        yield ex.wait(ex.panel.preview_popup_button.isEnabled,'Current result can be inspected',10)
        yield from actions.click(ex.panel.preview_popup_button)
        yield ex.wait(lambda:(popup:=ex.panel.preview._preview_popup) is not None and isValid(popup)
                      and popup.isVisible() and popup.objectName()=='cvProcessingPreviewWindow','Actual mask opens at readable size',5)
        popup=ex.panel.preview._preview_popup
        capture(ex,popup,ex.output/(name+'-large.png'))
        if hasattr(ex,'recording'):
            ex.set_host(popup)
            from .presentation import mask_result
            yield from mask_result(ex,'cv_'+role+'_result',popup,mask)
        yield from finish(ex)
        yield from actions.click(popup.close_button)
        if hasattr(ex,'recording'):ex.set_host(ex.selector)
    yield from finish(ex)
    if role=='fixture' and hasattr(ex,'recording'):
        from .demo import agent_entry
        yield from agent_entry(ex,ex.selector)
    descriptor = save_delivery(ex, ex.output / name, name=name)
    package = ProjectPackageReader().read(str(descriptor))
    if not package.ok:
        raise RuntimeError("Saved Screph processing project cannot be reopened")
    subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
    exported = next(s for s in subjects if s.source_binding["run_id"] in runs)
    bundle = generate_bundle(exported)
    if not bundle.ready:
        raise RuntimeError("Screph processing has no executable delivery")
    candidate = descriptor.parent / "cv_methods" / bundle.manifest["package_name"]
    for filename, data in bundle.files.items():
        if (candidate / filename).read_bytes() != data:
            raise RuntimeError("Saved processing differs from the owner-generated recipe")
    record = {"descriptor": str(descriptor), "package": str(candidate), "subject_id": exported.subject_id,
        "run_ids": sorted(runs), "parameters": hsv, "roi": exported.source_binding["roi"],
        "mask_sha256": sha256(mask.tobytes()).hexdigest(), "input": str(imported),
        "input_sha256": sha256(imported.read_bytes()).hexdigest()}
    expected_mask = ex.output / ("screph-mask"+('-'+role if role else '')+".npy")
    np.save(expected_mask, mask, allow_pickle=False)
    record["mask_file"] = str(expected_mask)
    if role:ex.final_evidence.setdefault('screph_processing_roles',{})[role]=record
    else:ex.final_evidence["screph_processing"] = record
    return record
