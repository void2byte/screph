"""Real Agent creates a dataset and annotates two photos, with visible review."""

from dataclasses import asdict
import json

from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtTest import QTest

from ..demo_timing import emit_timing
from ..demo_script_runtime import SceneCommands, scene_values
from .agent_annotation_texts import DESCRIPTIONS
from ..demonstration_speech import description_speech
from .annotation_fixture import materialize_fixture, proposals_by_frame, region_matches
from .agent_demo_presentation import DemoPresentation
from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable


def _annotation_task_finished(owner, window):
    # The owner publishes its final state in a queued _next() after the worker.
    return (not owner.jobs.is_running and not window.is_chat_busy()
            and owner.task_status(owner._job_id)["state"] not in {"preparing", "running"})


def agent_annotation(ex):
    from ai_agent.ui.action_card import AgentActionRecordCard
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot

    images, manifest = materialize_fixture(ex.context.workspace_root, ex.output, ex.parameters["fixture_directory"])
    capture = ex.selector.screen_capture_widget
    if capture.get_frame_count() or capture.has_pending_media_import():
        raise PrerequisiteUnavailable("Annotation demo requires an empty disposable timeline")
    selection_before = capture.get_timeline_selection_snapshot()
    ex.audit.watch("capture_frame_count", capture.get_frame_count)
    ex.audit.watch("capture_selection", lambda: asdict(capture.get_timeline_selection_snapshot()))
    ex.defer(capture.controller.apply_timeline_selection_snapshot, selection_before)
    ex.defer(capture.controller.clear_frames)
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.competencies.model_training.enabled", True)):
        ex.preserve_setting(key, value)
    window = yield from prepare_agent(ex)
    ex.annotation_window = window
    workspace = ex.selector.learning_workspace
    owner = workspace.dataset_assistant
    ex.annotation_owner = owner
    ex.clock = ActiveClock()
    ex.host = ex.selector
    demo = DemoPresentation(ex, ex.host)
    ex.annotation_presentation = demo
    ex.cursor, ex.overlay = demo.cursor, demo.overlay
    recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1280, 800), fps=int(ex.parameters["video_fps"]))
    ex.annotation_recording = recording
    ex.defer(recording.close)
    from application_test_lab.guided_tour.introduction import show_introduction
    from application_test_lab.narration import start_speaking, finish_speaking
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)

    active_scene = None
    def finish():
        nonlocal active_scene
        scene, active_scene = active_scene, None
        if scene is not None:
            yield from scene.after_action()
        else:
            yield from finish_speaking(ex, completed=demo.overlay.description_finished.emit)
        recording.end_step()

    def present(host, key, *, record=True, avoid=None):
        nonlocal active_scene
        title, text = (QCoreApplication.translate('AgentAnnotationDemo', part) for part in DESCRIPTIONS[key])
        yield from finish()
        ex.host = host
        host.showMaximized()
        host.raise_()
        host.activateWindow()
        demo.set_host(host)
        if avoid is not None:
            demo.avoid(avoid)
        values = scene_values(ex, key, {"title": title, "visual_text": text, "speech_text": description_speech(text)})
        recording.start_step({"id": key}, values["speech_text"], record=record)
        active_scene = SceneCommands(ex, key, defaults=values,
                                     present=lambda current: demo.present(current["title"], current["visual_text"]),
                                     completed=demo.overlay.description_finished.emit)
        yield from active_scene.before_action()

    yield from present(ex.selector, "images")
    paths = [str(images / row["file"]) for row in manifest["images"]]
    if not capture.controller.source_controller.replace_media_sources(paths):
        raise RuntimeError("Capture rejected the annotation fixture")
    yield ex.wait(lambda: capture.get_frame_count() == 2 and not capture.has_pending_media_import(),
                  "Two downloaded photographs were imported by Capture", 35)
    emit_timing(ex, "action_complete", step="images", target="Capture timeline", frame_count=2)
    selection = TimelineIntervalSelection(TimelineInterval(0, 1), selection_id="agent-demo")
    capture.controller.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((selection,), selection))
    for index in range(2):
        capture.go_to_frame(index)
        ex.selector.fit_image_action.trigger()
        yield ex.settle(.7)
    ex.check("Timeline holds two selected photographs", ((0, 1),), capture.get_selected_timeline_frame_ranges(),
             matches=capture.get_selected_timeline_frame_ranges() == ((0, 1),))
    emit_timing(ex, "select", step="images", target="Capture timeline", frame_range=[0, 1])
    yield from finish()

    names = manifest["classes"]
    model = ex.final_evidence["model"]
    task = (
        'Создай новый датасет детекции объектов с именем «Демонстрация агента» и классами '
        + ", ".join(f'«{name}»' for name in names)
        + '. Затем разметь оба снимка текущего таймлайна прямоугольными рамками: всех людей и все велосипеды, '
        'включая частично перекрытые и обрезанные краем кадра. Бананы не размечай. '
        f'Для распознавания изображений используй ту же модель {model} и то же подключение, что и в этом чате. '
        'Сначала подготовь создание датасета для подтверждения. После подтверждения продолжи задачу, '
        'прочитай актуальный датасет и таймлайн и подготовь запуск разметки двух кадров. '
        'После подтверждения запуска кратко сообщи, что результаты ожидают просмотра; не опрашивай задачу в цикле.'
    )
    yield from present(window, "task")
    window.set_initial_task(task)
    yield from demo.click(window.views.send_btn)
    yield from finish()
    applied = []
    for kind in ("learning.create_dataset", "learning.annotate_images"):
        yield ex.wait(lambda: not window.is_chat_busy(), "Agent prepared " + kind,
                      ex.context.model_budget.limits.native_request_seconds + 30)
        cards = [card for card in window.findChildren(AgentActionRecordCard)
                 if card.record().get("action_kind") == kind and card.apply_btn.isEnabled()]
        ex.check("Actual model prepared " + kind, 1, len(cards), matches=len(cards) == 1)
        card = cards[0]
        preview = card.record().get("metadata", {}).get("preview_payload", {})
        if kind == "learning.create_dataset":
            ex.check("Dataset classes come from the user task", sorted(names), sorted(preview.get("class_names", [])),
                     matches=sorted(preview.get("class_names", [])) == sorted(names))
        else:
            profile_id = ex.selector.settings_manager.get_setting("llm.roles.agent.profile_id")
            ex.check("Model selected two timeline images and the configured model", [2, model, "timeline"], preview,
                     matches=preview.get("image_count") == 2 and preview.get("model_id") == model
                     and preview.get("source") == "timeline" and preview.get("profile_id") == profile_id)
        emit_timing(ex, "action_complete", step="task" if kind == "learning.create_dataset" else "create",
                    target="Agent action proposal", action_kind=kind)
        window.views.tabs.setCurrentWidget(window.views.actions_scroll)
        yield ex.settle(.2)
        yield from present(window, "create" if kind == "learning.create_dataset" else "annotate")
        yield from demo.click(card.apply_btn)
        yield from finish()
        applied.append(kind)
        yield ex.settle(.3)

    yield ex.wait(lambda: _annotation_task_finished(owner, window),
                  "Agent annotation and its continuation finished",
                  ex.context.model_budget.limits.native_request_seconds + 2 * ex.context.model_budget.limits.request_seconds + 60)
    status = owner.task_status(owner._job_id)
    ex.check("Real model returned proposals for both images", ["reviewing", 2], status,
             matches=status["state"] == "reviewing" and status["ready"] == 2)
    store = workspace.current_store
    ex.check("Review has not imported unapproved images", 0, len(store.list_samples()), matches=not store.list_samples())
    emit_timing(ex, "action_complete", step="annotate", target="Agent annotation proposals",
                ready=status["ready"])
    class_names = {item.class_id: item.name for item in store.list_classes()}
    dialog = owner.dialog
    dialog.preview.set_staged_regions(True)
    dialog.resize(1280, 800)
    localization = []
    proposals = proposals_by_frame(owner, workspace._artifacts, frame_count=2)
    for index, (proposal, source) in enumerate(zip(proposals, manifest["images"])):
        yield from present(dialog, "review", record=False)
        item = next(dialog.results.item(row) for row in range(dialog.results.count())
                    if dialog.results.item(row).data(Qt.ItemDataRole.UserRole) == proposal.sample_id)
        dialog.results.setCurrentItem(item)
        yield ex.wait(lambda: not owner.preview_jobs.is_running and dialog.preview.regions == proposal.regions,
                      "Original image and model regions are ready for review", 20)
        matches, scores = region_matches(proposal.regions, class_names, source["expected_objects"])
        localization.append({"file": source["file"], "iou": scores,
                             "regions": [region.as_dict() for region in proposal.regions]})
        ex.check("Model found the expected classes and object locations", "one box per object; IoU >= 0.35", localization[-1], matches=matches)
        yield from present(dialog, "regions", avoid=dialog.preview)
        for region_index, region in enumerate(proposal.regions):
            yield from finish_speaking(ex, completed=demo.overlay.description_finished.emit)
            label = class_names[region.class_id]
            demo.present(QCoreApplication.translate('AgentAnnotationDemo', "Объект {number}").format(number=region_index+1), label)
            start_speaking(ex, label)
            yield from demo.reveal(dialog.preview, region_index, label)
            yield from finish_speaking(ex, completed=demo.overlay.description_finished.emit)
        screenshot = ex.output / f"annotation-{index+1}.png"
        if not dialog.grab().save(str(screenshot)):
            raise RuntimeError("Could not save the annotation review screenshot")
        # Normal human review gesture; the model has no apply capability.
        from application_test_lab.guided_tour.visibility import reveal_item
        yield from reveal_item(demo, dialog.results, dialog.results.indexFromItem(item))
        point = dialog.results.visualItemRect(item).center()
        yield from demo.point(dialog.results)
        QTest.mouseClick(dialog.results.viewport(), Qt.MouseButton.LeftButton,
                         pos=QPoint(dialog.results.visualItemRect(item).left()+9, point.y()))
        ex.check("Reviewed proposal selected", Qt.CheckState.Checked.value, item.checkState().value,
                 matches=item.checkState() == Qt.CheckState.Checked)
        emit_timing(ex, "select", step="regions", target="Annotation review", sample_id=proposal.sample_id)
        yield from finish()
    yield from present(dialog, "save")
    yield from demo.click(dialog.apply)
    yield ex.wait(lambda: not owner.jobs.is_running, "Reviewed annotations committed through Learning owner", 30)
    samples = store.list_samples()
    ex.check("Dataset contains exactly two annotated images", [2, sum(len(p.regions) for p in proposals)],
             [len(samples), sum(len(store.list_objects(s.sample_id)) for s in samples)],
             matches=len(samples) == 2 and sum(len(store.list_objects(s.sample_id)) for s in samples) == sum(len(p.regions) for p in proposals))
    ex.check("Accepted labels retain the required review state", ["needs_review"]*2,
             [s.state.review_state.value for s in samples], matches=all(s.state.review_state.value == "needs_review" for s in samples))
    emit_timing(ex, "action_complete", step="save", target="Reviewed dataset", sample_count=len(samples))
    yield from finish()
    # Return to the actual dataset, not whichever Selector tab was left open.
    ex.host = ex.selector
    demo.set_host(ex.selector)
    ex.selector.showMaximized()
    ex.selector.capture_dock.show()
    ex.selector.capture_tabs.setCurrentWidget(workspace.learning_page)
    dataset_panel = workspace.dataset_stack.currentWidget()
    if dataset_panel is not workspace.detection_panel:
        raise RuntimeError("Saved detection dataset is not the visible Learning page")
    yield from demo.point(dataset_panel.summary_label)
    yield from present(ex.selector, "saved")
    yield from finish()
    yield from present(window, "usage")
    window.views.tabs.setCurrentIndex(0)
    yield from demo.click(window.views.usage_button)
    yield ex.settle(.5)
    ex.check("Clickable token counter shows actual native usage", "> 0", window.views.usage_snapshot().total_tokens,
             matches=(window.views.usage_snapshot().total_tokens or 0) > 0 and window._usage_dialog.isVisible())
    statistics = window._usage_dialog
    statistics.resize(640, 480)
    yield from present(statistics, "statistics", avoid=statistics.details_label)
    yield ex.settle(1.2)
    if not statistics.grab().save(str(ex.output / "token-statistics.png")):
        raise RuntimeError("Could not save token statistics")
    yield from finish()
    demo.set_host(window)
    ex.host = window
    statistics.close()
    recording.close()
    ex.final_evidence.update(dataset_path=str(store.database_path), dataset_id=store.draft_id,
        classes=class_names, localization=localization, fixture_manifest=str(images / "manifest.json"),
        applied_tools=applied, agent_usage=window._usage_accumulator.snapshot(),
        movie_manifest=str(ex.output / "movie.json"),
        coverage="configured model → create dataset/classes → annotate actual timeline images → cursor review → accepted dataset")
    (ex.output / "tour-report.json").write_text(json.dumps({"status": "passed", "preset": "agent-annotation"}), encoding="utf-8")
