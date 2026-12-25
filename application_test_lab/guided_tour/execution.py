"""A finite scenario on top of the LiveCVWorkflowExecution owner, not a new harness."""
from __future__ import annotations

from application_test_lab.selector_readiness import selector_ready
import json
from pathlib import Path
import platform
import subprocess
from time import monotonic
import traceback
from uuid import uuid4
import PySide6
from PySide6.QtCore import QCoreApplication, QObject, QLocale
from PySide6.QtWidgets import QApplication
from ui_common.demo_timing import DemoTiming
from ..cv_workflow_base import LiveCVWorkflowExecution
from ..demo_timing import traced_predicate
from ..demonstration_speech import step_speech, result_speech
from ..demo_script_runtime import run_scene, scene_values
from ..demo_errors import SceneFailure, attempt_scene
from ..canvas.scene import CanvasScene
from ..canvas.cv_fixture import CanvasCVFixture
from ..journeys.base import PrerequisiteUnavailable
from .catalog import GUIDED_TOUR_SCENARIOS
from .clock import ActiveClock
from .fixtures import write_images
from .io_utils import digest, write_json
from .overlay import TourOverlay, TourCursor
from .recording import TourRecording
from .scenario import BASE_SHA, load, select
from .steps_canvas import CanvasSteps
from .steps_cv import CVSteps
from .steps_delivery import DeliverySteps
from .capture_admission import require_empty_capture


def present_step_action(tour, step, action, *, visible, website=False):
    """Keep action demonstrations concurrent; narrate file inspections only when open."""
    after = step.get("narration_phase", "during_action") == "after_action"
    from ..demo_authoring import scene_edit
    if (not visible or (not tour.parameters.get("editor_mode") and
            (not tour.parameters.get("demo_script") or scene_edit(tour, step["id"]) is None))):
        from ..narration import start_speaking, finish_speaking
        if visible and not after:
            start_speaking(tour, step_speech(step, website=website))
        from ..demo_visual_runtime import run_visual_cues
        yield from action()
        from ..demo_timing import emit_timing
        emit_timing(tour, "action_complete", action=step.get("id", ""))
        if visible and after:
            start_speaking(tour, step_speech(step, website=website))
        if visible:
            yield from run_visual_cues(tour, step["id"], "after")
        yield from finish_speaking(tour, completed=tour.overlay.description_finished.emit)
        return
    values = {"title": step["title"], "visual_text": step.get("narration", ""),
              "speech_text": step_speech(step, website=website) if visible else "",
              "commands": ([{"kind": "action"}, {"kind": "narration"}] if after else
                           [{"kind": "narration"}, {"kind": "action"}])}
    yield from run_scene(tour, step["id"], action, defaults=values,
                         completed=tour.overlay.description_finished.emit, present_result=False)


class GuidedTourExecution(CanvasSteps, CVSteps, DeliverySteps, LiveCVWorkflowExecution):
    def __init__(self, context, *, parameters=None, parent=None, scenario_id="demo.guided-tour"):
        super().__init__(context, image_id='guided-tour', parent=parent)
        # The same short-path reason as in the existing authoring_cycle:
        # deep project artifacts on Windows must not get extra nesting.
        self.output = context.workspace_root / f'tour-{uuid4().hex[:8]}'
        raw = dict(parameters or {})
        self.scenario_id = scenario_id
        specs = next(item.parameters for item in GUIDED_TOUR_SCENARIOS if item.scenario_id == scenario_id)
        if set(raw) - {p.name for p in specs}:
            raise ValueError('Неизвестные параметры учебного тура')
        self.parameters = {}
        for spec in specs:
            value = raw.get(spec.name, spec.default)
            spec.validate(value)
            self.parameters[spec.name] = value
        self.timing = DemoTiming.from_parameters(self.parameters)
        self.timing = self.timing.for_description_mode(
            show_hints=self.parameters['show_hints'],
            narration_enabled=self.parameters['narration_enabled'])
        self.timer.setInterval(25)
        self.story = load(chapter=self.parameters['chapter'])
        self.steps, self.visible_ids = select(self.story, self.parameters['preset'],
                                            self.parameters['chapter'], self.parameters['scope'])
        if not self.steps:
            raise ValueError('Выбранная глава не имеет подключённых шагов')
        self.records = [{'id': s['id'], 'action': s['action'], 'status': 'not_started',
                         'in_recording': s['id'] in self.visible_ids, 'kind': s['kind'],
                         'evidence': [], 'gate': s['gate']} for s in self.steps]
        self.clock = ActiveClock()
        self.metadata = {}
        self.subjects = {}
        self.cv_records = {}
        self.pending_cv = None
        self.cv_outcome = None
        self.runtime = None
        self.recording = None
        self.host = None
        self.current_record = None
        self.pause_pending = False
        self.gesture_active = False
        self.held_point = None
        self.recordable_ready = False
        self.finish_status = 'running'
        self.finish_error = ''
        self.cleanup_started = False
        self.cleanup_errors = []
        self.pauses = []

    def _settle(self, seconds=0.25):
        target = self.clock.elapsed() + seconds
        return self._wait(lambda: self.clock.elapsed() >= target,
                          f'Выдержка кадра {seconds:.2f} с', seconds + 3, expected_duration_s=seconds)

    def _wait(self, predicate, message, seconds=25, *, expected_duration_s=None):
        return super()._wait(traced_predicate(self, predicate, message, timeout_s=seconds,
                                             expected_duration_s=expected_duration_s), message, seconds)

    def _add_evidence(self, **evidence):
        if self.current_record is not None:
            self.current_record['evidence'].append(evidence)
            from ..verification_log import bounded_json
            print('[demo-check] ' + bounded_json(dict(event='evidence', scenario=self.scenario_id,
                  step=self.current_record['id'], evidence=evidence)), flush=True)

    def _hide_tour_magnifier(self, *_):
        # Source changes normally restore the saved preference. This connection
        # runs afterwards, synchronously, so a new image cannot re-enable the
        # magnifier in a recorded frame. Never write the user's preference.
        manager = self.selector.ui_manager
        manager.toggle_magnifier(False, persist=False)

    def set_host(self, host):
        self.host = host
        if hasattr(self, 'overlay') and self.overlay.parentWidget() is not host:
            self.overlay.set_host(host)
            self.cursor.set_host(host)
        if hasattr(self, 'overlay'):
            self.overlay.reflow()
            self.overlay.setVisible(self.overlay.hints_enabled)

    def _toggle_pause(self):
        if self.done:
            return
        if self.clock.paused:
            elapsed = self.clock.resume()
            if hasattr(self, 'demo_narration'):
                self.demo_narration.resume()
            if self.waiting is not None:
                predicate, message, deadline = self.waiting
                self.waiting = (predicate, message, deadline + elapsed)
            self.pauses.append({'duration_wall_s': elapsed, 'step': self.current_record['id'] if self.current_record else None})
            self.overlay.set_paused(False)
            self.overlay.set_status(self.tr('Продолжение. Проверяем фактическое состояние операции.'))
            self.cursor.resume()
            return
        if self.gesture_active:
            self.pause_pending = not self.pause_pending
            self.overlay.set_status(self.tr('Пауза запрошена: текущий жест сначала завершится.'))
            return
        self._pause_now()

    def _pause_now(self):
        self.pause_pending = False
        self.clock.pause()
        if hasattr(self, 'demo_narration'):
            self.demo_narration.pause()
        self.cursor.pause()
        self.overlay.set_paused(True)

    def suspend_for_model_review(self):
        super().suspend_for_model_review()
        self._review_owns_clock_pause = not self.clock.paused
        if self._review_owns_clock_pause:
            self.clock.pause()
            if hasattr(self, 'demo_narration'):
                self.demo_narration.pause()

    def resume_from_model_review(self):
        if self._review_owns_clock_pause:
            self.clock.resume()
            if hasattr(self, 'demo_narration'):
                self.demo_narration.resume()
        super().resume_from_model_review()

    def _advance(self):
        if self.done or self.advancing:
            return
        try:
            from ..demo_editor import block_execution
            if block_execution(self):
                return
            if self.recording is not None:
                self.recording.check()
            if hasattr(self, 'overlay') and self.overlay.property('tourLayoutError'):
                raise RuntimeError(str(self.overlay.property('tourLayoutError')))
            if (hasattr(self, 'original_magnifier_enabled')
                    and self.selector.ui_manager.is_magnifier_visible()):
                raise RuntimeError('Лупа включилась во время демонстрации')
            if self.pause_pending and not self.gesture_active:
                self._pause_now()
            if self.clock.paused:
                if self.clock.paused_seconds() > self.parameters['max_pause_seconds']:
                    raise TimeoutError('Превышена максимальная пауза тура')
                if self.modal_errors:
                    raise RuntimeError(self.modal_errors[-1])
                return
        except Exception as exc:
            self._finish(str(exc), traceback.format_exc())
            return
        super()._advance()

    def _pending_scene_error(self):
        # Deliver an asynchronous chapter failure once, at its current yield.
        # The scene boundary owns the notice and the next step, not this timer.
        seen = getattr(self, '_reported_chapter_errors', set())
        self._reported_chapter_errors = seen
        for name in ('canvas_project_chapter', 'cv_pipeline_chapter',
                     'video_import_chapter', 'screen_capture_chapter', 'capture_codex_chapter'):
            chapter = getattr(self, name, None)
            error = getattr(chapter, 'error', '')
            if error and (name, error) not in seen:
                seen.add((name, error))
                if any(row['error'] == error for row in self.final_evidence.get('demo_scene_errors', [])):
                    continue  # Its synchronous chapter check already showed the notice.
                kind = PrerequisiteUnavailable if getattr(chapter, 'blocked', False) else RuntimeError
                return kind(error)
        return None

    def _setup(self):
        # The marker is issued only by the local launcher for a fresh, non-personal workspace.
        marker = self.context.workspace_root / '.screph-tour-workspace.json'
        if not marker.is_file() or marker.is_symlink():
            raise PrerequisiteUnavailable('Нет маркера изолированного workspace: запустите scripts/dev/run_screph_tour.py')
        identity = json.loads(marker.read_text(encoding='utf-8'))
        if (identity.get('format') != 'screph.tour-workspace.v1'
                or Path(identity.get('workspace', '')).resolve() != self.context.workspace_root.resolve()):
            raise PrerequisiteUnavailable('Маркер относится к другому workspace')
        self.metadata = self._metadata()
        self.selector = self.context.ensure_selector()
        require_empty_capture(self.selector.screen_capture_widget)
        from ..journeys.save_context import capture_save_context
        self.save_context_snapshot = capture_save_context(self)
        self.panel = self.selector.cv_panel_widget
        self.original_cv_layout = self.panel.layout_controller.snapshot()
        self.original_size = self.selector.size()
        self.original_window_geometry = self.selector.saveGeometry()
        self.original_tab = self.selector.capture_tabs.currentWidget()
        self.original_profile = self.selector.action_handler.get_save_profile()
        self.old_cv_options = {name: getattr(self.panel, name).isChecked() for name in
                              ('auto_recalculate_result_chk', 'auto_apply_future_chk', 'apply_to_full_image_chk')}
        self.language_manager = self.context.application.main_window.translation_manager
        self.original_language = self.language_manager.current_language
        if not self.language_manager.change_language(self.parameters['ui_locale'], persist=False):
            raise PrerequisiteUnavailable('Ресурсы выбранного языка UI недоступны; тур не собирает и не скачивает переводы')
        screen = self.selector.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry()
        if available.width() < 1280 or available.height() < 720:
            raise PrerequisiteUnavailable('Для читаемого тура нужно не меньше 1280×720 логических пикселей окна')

        yield self._wait(lambda: selector_ready(self.selector),
                         'Selector не закончил стартовую композицию', 35)
        # Apply the presentation geometry after project restoration.
        self.selector.showMaximized()
        yield self._wait(self.selector.isMaximized, 'Selector не развернулся на весь экран', 10)
        yield self._settle(.15)
        if not available.contains(self.selector.geometry()):
            raise AssertionError('Часть Selector находится за границами экрана')
        self.original_magnifier_enabled = self.selector.ui_manager.is_magnifier_visible()
        self._magnifier_source_connection = self.selector.canvas_controller.source_image_changed.connect(
            self._hide_tour_magnifier)
        self._hide_tour_magnifier()
        self.metadata['magnifier_disabled_for_tour'] = True
        # Startup and geometry waits may deliver a queued source replacement.
        # Recheck immediately before acquiring Canvas/Capture for the fixture.
        require_empty_capture(self.selector.screen_capture_widget)
        self.scene = CanvasScene(self.selector, self.context, performance=self.performance)
        self.cv_fixture = CanvasCVFixture(self.panel)
        self.cv_fixture.prepare()
        for name in self.old_cv_options:
            getattr(self.panel, name).setChecked(False)
        self.selector.screen_capture_widget.clear_project_timeline()
        self.scene.prepare()
        yield self._settle(0.35)
        from .panel_focus import CapturePanelFocus
        self.panel_focus = CapturePanelFocus(self.selector, self._settle,
                                              timing=self.timing)
        self.recordable_ready = True
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        self.images = self.output / 'inputs'
        self.fixture_manifest = write_images(self.images, self.parameters['seed'])
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE
        # Presence in the catalog does not mean a performed operation or a ready model.
        self.metadata['cv_ui_catalog_listed_not_executed'] = [
            {'key': self.panel.single_method_box.itemData(i, MODE_KEY_ROLE),
             'label': self.panel.single_method_box.itemText(i)}
            for i in range(self.panel.single_method_box.count())
            if self.panel.single_method_box.itemData(i, MODE_KEY_ROLE) is not None]
        self.metadata.update(locale_actual=self.language_manager.current_language,
                             viewport_logical=[self.selector.width(), self.selector.height()],
                             dpr=self.selector.devicePixelRatioF(),
                             screen_logical_dpi=screen.logicalDotsPerInch(),
                             screen_physical_dpi=screen.physicalDotsPerInch())
        self.host = self.selector
        self.overlay = TourOverlay(self.selector)
        self.overlay.set_hints_enabled(self.parameters['show_hints'])
        self.cursor = TourCursor(self.selector, active_clock=self.clock, timing=self.timing)
        self.cursor.position_changed.connect(self.overlay.follow_cursor)
        self.overlay.pause_requested.connect(self._toggle_pause)
        self.overlay.cancel_requested.connect(self.cancel)
        self._cv_connection = self.panel.context_ports.jobs.completed.connect(self._cv_completed)
        self.recording = TourRecording(self, video=self.parameters['video'] and self.parameters['preset'] != 'screenshots',
                                       viewport=(1280, 800), fps=int(self.parameters['video_fps']))
        write_json(self.output / 'preflight.json', {
            'status': 'core_ready', 'metadata': self.metadata, 'parameters': self.parameters,
            'gates': self.story['gates'], 'all_gates_checked_live': False,
            'note': 'Неподключённые адаптеры блокируются до любого внешнего вызова; доступ к провайдерам не проверяется'})

    def _workflow(self):
        yield from self._setup()
        from .introduction import show_introduction
        yield from show_introduction(self, self.scenario_id, settle=self._settle)
        if self.parameters['chapter'] == 'canvas_project':
            from .canvas_project import CanvasProjectChapter
            self.canvas_project_chapter = CanvasProjectChapter(self)
            self.canvas_project_chapter.prepare()
        if self.parameters['chapter'] == 'project_code':
            from .project_code import ProjectCodeChapter
            self.project_code_chapter = ProjectCodeChapter(self)
        if self.parameters['chapter'] == 'cv_pipeline':
            from .cv_pipeline import CVPipelineChapter
            self.cv_pipeline_chapter = CVPipelineChapter(self)
            yield from self.cv_pipeline_chapter.prepare()
        if self.parameters['chapter'] == 'processing_panel':
            from .processing_panel import ProcessingPanelChapter
            self.processing_panel_chapter = ProcessingPanelChapter(self)
            yield from self.processing_panel_chapter.prepare()
        if self.parameters['chapter'] == 'video_import':
            from .video_import import VideoImportChapter
            self.video_import_chapter = VideoImportChapter(self)
            yield from self.video_import_chapter.prepare()
        if self.parameters['chapter'] == 'screen_capture':
            from .screen_capture import ScreenCaptureChapter
            self.screen_capture_chapter = ScreenCaptureChapter(self)
            yield from self.screen_capture_chapter.prepare()
        if self.parameters['chapter'] == 'screen_capture_codex':
            from .screen_capture_codex import ScreenCaptureCodexChapter
            self.capture_codex_chapter = ScreenCaptureCodexChapter(self)
            yield from self.capture_codex_chapter.prepare()
        if self.parameters['chapter'] == 'cv_methods':
            from .cv_methods import CVMethodsChapter
            self.cv_methods_chapter = CVMethodsChapter(self)
            yield from self.cv_methods_chapter.prepare()
        actions = {
            'orient': self._act_orient, 'import_images': self._act_import_images,
            'draw_search': self._act_draw_search, 'draw_template': self._act_draw_template,
            'draw_feature': self._act_draw_feature, 'relation': self._act_relation,
            'search_cv': self._act_search_cv, 'template_cv': self._act_template_cv,
            'cv_modes': self._act_cv_modes, 'dataset': self._act_dataset,
            'save_project': self._act_save_project, 'prepare_program': self._act_prepare_program,
            'run_program': self._act_run_program, 'show_results': self._act_show_results,
            'recap': self._act_recap, 'datasets_panel': self._act_datasets_panel,
            'cv_method_panel': self._act_cv_method_panel,
            'capture_codex': self._act_capture_codex,
            'screen_capture_panel': self._act_screen_capture_panel,
            'video_import_panel': self._act_video_import_panel,
            'cv_pipeline_panel': self._act_cv_pipeline_panel,
            'processing_panel': lambda: self.processing_panel_chapter.run(self.current_record['id']),
            'canvas_project_panel': lambda: self.canvas_project_chapter.run(self.current_record['id']),
            'project_code_panel': lambda: self.project_code_chapter.run(self.current_record['id'])}
        for index, (step, record) in enumerate(zip(self.steps, self.records)):
            self.current_record = record
            record.update(status='running', start_wall=monotonic(), start_active=self.clock.elapsed())
            visible = step['id'] in self.visible_ids
            outcome = yield from attempt_scene(
                self, step['id'], step['title'],
                lambda: self._present_step(step, record, visible, index, actions),
                recover=self._recover_step)
            if isinstance(outcome, SceneFailure):
                record.update(status='failed', error=outcome.error, success_screenshot=False)
            record.update(duration_active_s=self.clock.elapsed()-record['start_active'],
                          duration_wall_s=monotonic()-record['start_wall'])
            from ..verification_log import bounded_json
            print('[demo-check] ' + bounded_json(dict(event='scene_check', scenario=self.scenario_id,
                  step=step['id'], expected=step['success_on_screen'], status=record['status'],
                  duration_active_s=record['duration_active_s'], duration_wall_s=record['duration_wall_s'],
                  error=record.get('error', ''))), flush=True)
            self.recording.end_step()
            self._write_tour_report('running')
            if self.parameters['pause_between_steps'] and visible and index + 1 < len(self.steps):
                self._pause_now()
                yield self._settle(0)
        self.current_record = None
        if any(record['status'] == 'blocked' for record in self.records):
            raise PrerequisiteUnavailable('Подключённые главы завершены; полный тур содержит неподключённые главы')

    def _recover_step(self, error):
        for name in ('canvas_project_chapter', 'video_import_chapter', 'screen_capture_chapter', 'capture_codex_chapter'):
            chapter = getattr(self, name, None)
            if chapter is not None:
                chapter.recover_scene(error)

    def _present_step(self, step, record, visible, index, actions):
        narration = step['website_narration'] if self.parameters['preset'] == 'website' and visible else step['narration']
        values = scene_values(self, step['id'], {"title": step['title'], "visual_text": narration,
                              "speech_text": step_speech(step, website=self.parameters['preset'] == 'website'),
                              "result_text": step['success_on_screen'], "result_speech": result_speech(step)})
        from ..demo_authoring import scene_edit
        if scene_edit(self, step['id']) is not None:
            step = dict(step, title=values['title'], narration=values['speech_text'],
                        website_narration=values['speech_text'], on_screen=values['visual_text'],
                        success_on_screen=values['result_text'], result_narration=values['result_speech'])
            narration = values['visual_text']
        record['narration'] = narration
        self.overlay.present(step, narration, preparing=not visible)
        reading = self.parameters['show_hints'] and not self.parameters['narration_enabled']
        record['caption_reading_seconds'] = self.timing.reading_seconds(
            self.overlay.title.text(), self.overlay.caption.text(),
            self.overlay.narration.text(), self.overlay.status.text()) if reading else 0
        self.recording.start_step(step, narration, record=visible)
        from ..narration import normalized_text, start_speaking, finish_speaking
        self.progress.emit(round(index * 100 / len(self.steps)), f"{step['id']}: {step['title']}")
        if reading:
            yield self._settle(self.timing.chapter_lead)
        if step['gate']:
            if scene_edit(self, step['id']) is None:
                if visible:
                    start_speaking(self, step_speech(step, website=self.parameters['preset'] == 'website'))
            else:
                def gated_action():
                    yield from ()
                yield from present_step_action(self, step, gated_action, visible=visible,
                                               website=self.parameters['preset'] == 'website')
            record.update(status='blocked', reason=self.story['gates'][step['gate']]['reason'],
                          success_screenshot=False)
            self.overlay.set_status(self.story['gates'][step['gate']].get('user_reason', record['reason']))
            result_reading = self.timing.reading_seconds(self.overlay.status.text()) if reading else 0
            remaining = record['caption_reading_seconds'] - (self.clock.elapsed()-record['start_active'])
            yield from finish_speaking(self, completed=self.overlay.description_finished.emit)
            if reading:
                yield self._settle(max(self.timing.result_hold, result_reading, remaining))
        else:
            # The speech describes Canny settings and its mask. Establish the
            # selected input before it starts, without computing a result.
            cv_case = {'search_cv': 'search', 'template_cv': 'template'}.get(step['action'])
            if cv_case is not None:
                yield from self._select_case(cv_case)
            if step['action'] == 'cv_modes':
                yield from self._show_cv_editor('pipeline_linear')
            from ..demo_timing import emit_timing
            emit_timing(self, 'scene_ready', scene=step['id'])
            yield from present_step_action(
                self, step, actions[step['action']], visible=visible,
                website=self.parameters['preset'] == 'website',
            )
            self.overlay.set_status(step['success_on_screen'])
            if visible and result_speech(step):
                start_speaking(self, result_speech(step))
            target_seconds = (step['website_s'] if self.parameters['preset'] == 'website' else step['duration_s'])
            target_seconds *= 100 / self.parameters['speed_percent']
            if not reading or not visible or self.parameters['preset'] == 'screenshots':
                target_seconds = 0
            target_seconds = max(target_seconds, record['caption_reading_seconds'])
            remaining = target_seconds - (self.clock.elapsed() - record['start_active'])
            record['result_reading_seconds'] = self.timing.reading_seconds(self.overlay.status.text()) if reading else 0
            record['result_hold_seconds'] = max(self.timing.result_hold, remaining,
                                                record['result_reading_seconds']) if reading else 0
            if record['result_hold_seconds']:
                yield self._settle(record['result_hold_seconds'])
            yield from finish_speaking(self, completed=self.overlay.description_finished.emit)
            if visible and self.parameters['screenshots']:
                record['screenshots'] = self.recording.snapshot(step['screenshot']['name'])
            record['status'] = 'passed'

    def _act_datasets_panel(self):
        if not hasattr(self, 'dataset_chapter'):
            from .datasets_panel import DatasetPanelChapter
            self.dataset_chapter = DatasetPanelChapter(self)
        return self.dataset_chapter.run(self.current_record['id'])

    def _act_cv_method_panel(self):
        return self.cv_methods_chapter.run(self.current_record['id'])

    def _act_video_import_panel(self):
        return self.video_import_chapter.run(self.current_record['id'])

    def _act_cv_pipeline_panel(self):
        return self.cv_pipeline_chapter.run(self.current_record['id'])

    def _act_screen_capture_panel(self):
        return self.screen_capture_chapter.run(self.current_record['id'])

    def _act_capture_codex(self):
        return self.capture_codex_chapter.run(self.current_record['id'])

    def _metadata(self):
        from ..runtime_commands import packaged
        from utils.app_paths import get_resource_file
        repo = Path(__file__).resolve().parents[2]
        info = {'base_sha': BASE_SHA, 'local_head': None, 'dirty': None,
                'scenario_version': self.story['version'],
                'scenario_sha256': digest(json.dumps(self.story, ensure_ascii=False, sort_keys=True).encode('utf-8')
                    if self.parameters['chapter'] in {'datasets', 'cv_methods', 'screen_capture_codex', 'screen_capture', 'video_import', 'cv_pipeline', 'processing_panel', 'canvas_project', 'project_code'} else get_resource_file('application_test_lab', 'guided_tour', 'scenario.ru.json').read_bytes()),
                'scenario_hash_kind': 'canonical-json-sortkeys' if self.parameters['chapter'] in {'datasets', 'cv_methods', 'screen_capture_codex', 'screen_capture', 'video_import', 'cv_pipeline', 'processing_panel', 'canvas_project', 'project_code'} else 'file-bytes',
                'tour_source_sha256': {p.name: digest(p.read_bytes()) for p in sorted(Path(__file__).parent.glob('*.py'))},
                'python': platform.python_version(),
                'pyside': PySide6.__version__, 'qt_platform': QApplication.platformName(),
                'version': QCoreApplication.applicationVersion() or None,
                'system_locale': QLocale.system().name(), 'locale_requested': self.parameters['ui_locale'],
                'seed': self.parameters['seed'], 'source_only': not packaged(),
                'pace': self.parameters['pace'], 'timing_seconds': vars(self.timing),
                'external_requests_dispatched_by_tour': 0, 'training_started_by_tour': False,
                'capture_scope': 'managed QWidget only'}
        if packaged():
            return info
        try:
            head = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True,
                                  text=True, timeout=5, check=True).stdout.strip()
            dirty = subprocess.run(['git', '-C', str(repo), 'status', '--porcelain', '--untracked-files=normal'],
                                   capture_output=True, timeout=5, check=True).stdout
            info.update(local_head=head, dirty=bool(dirty), base_matches=(head == BASE_SHA))
        except (OSError, subprocess.SubprocessError) as exc:
            info['git_metadata_error'] = type(exc).__name__
        return info

    def _screenshot(self, name):
        if not self.recordable_ready or self.host is None:
            return ''  # Do not save frames before the demonstration is ready.
        path = self.output / (name + '.png')
        if not self.host.grab().save(str(path), 'PNG'):
            raise RuntimeError('Не удалось сохранить диагностический кадр')
        return str(path)

    def _finish(self, error='', detail='', *, blocked=False):
        if self.done:
            return
        budget_reason = getattr(getattr(self.context, 'model_budget', None), 'stopped', '')
        if self.cancel_requested:
            error, blocked = (self.tr('Обращение к модели остановлено лимитом Test Lab: {reason}').format(
                                  reason=budget_reason)
                              if budget_reason else 'Тур отменён пользователем'), False
        if self.cancel_requested:
            self.finish_status = 'failed' if budget_reason else 'cancelled'
        else:
            self.finish_status = 'blocked' if blocked else 'failed' if error else 'passed'
        self.finish_error = error
        if self.current_record is not None and self.current_record['status'] == 'running':
            self.current_record.update(status=self.finish_status, error=error)
        if hasattr(self, 'overlay'):
            try:
                self.overlay.set_status('Отменено' if self.cancel_requested else ('Ошибка: ' + error) if error else 'Тур завершён')
            except RuntimeError:
                self.cleanup_errors.append('Не удалось обновить финальную плашку')
        super()._finish(error, detail, blocked=blocked)
        # The guard may detect a late error after cleanup: the final owner report is more authoritative.
        authoritative = self.output / 'workflow-report.json'
        if authoritative.exists():
            result = json.loads(authoritative.read_text(encoding='utf-8'))
            if result['status'] != 'passed' and self.finish_status == 'passed':
                self.finish_status, self.finish_error = result['status'], result.get('error', '')
                self._write_tour_report(self.finish_status)

    def _write_tour_report(self, status):
        write_json(self.output / 'tour-report.json', {
            'format': 'screph.guided-tour-report.v1', 'status': status, 'error': self.finish_error,
            'preset': self.parameters['preset'], 'scope': self.parameters['scope'],
            'chapter': self.parameters['chapter'], 'metadata': self.metadata,
            'steps': self.records, 'pauses': self.pauses, 'cleanup_errors': self.cleanup_errors,
            'cv_records': self.cv_records, 'all_capabilities_demonstrated': False,
            'demo_script_scenes': self.final_evidence.get('demo_script_scenes', []),
            'scene_errors': self.final_evidence.get('demo_scene_errors', []),
            'gates': self.story['gates'], 'process_shutdown_qualified_here': False,
            'process_shutdown_evidence_owner': 'Application Test Lab batch/controller exit receipt'})

    def _cleanup(self):
        if self.cleanup_started:
            return
        self.cleanup_started = True
        if hasattr(self, 'demo_narration'):
            self.demo_narration.stop()
        def attempt(label, callback):
            try:
                callback()
            except Exception as exc:
                self.cleanup_errors.append(f'{label}: {type(exc).__name__}: {exc}')
        if self.recording is not None:
            attempt('Запись', self.recording.close)
        if hasattr(self, '_cv_connection'):
            attempt('CV connection', lambda: QObject.disconnect(self._cv_connection))
        if hasattr(self, 'flow'):
            attempt('Закрытие последовательности', self.flow.close)
        if hasattr(self, 'panel_focus'):
            attempt('Lower panel height', self.panel_focus.close)
        if hasattr(self, 'project_code_chapter'):
            attempt('Screph Code: агент и программа', self.project_code_chapter.close)
        if hasattr(self, 'canvas_project_chapter'):
            attempt('Основной маршрут Canvas', self.canvas_project_chapter.close)
        if hasattr(self, 'cv_pipeline_chapter'):
            attempt('Глава линейной цепочки', self.cv_pipeline_chapter.close)
        if hasattr(self, 'processing_panel_chapter'):
            attempt('Панель компьютерного зрения', self.processing_panel_chapter.close)
        if hasattr(self, 'video_import_chapter'):
            attempt('Глава импорта видео', self.video_import_chapter.close)
        if hasattr(self, 'screen_capture_chapter'):
            attempt('Глава захвата окна', self.screen_capture_chapter.close)
        if hasattr(self, 'capture_codex_chapter'):
            attempt('Учебный захват Codex', self.capture_codex_chapter.close)
        if hasattr(self, 'cv_methods_chapter'):
            attempt('Глава операции обработки', self.cv_methods_chapter.close)
        if hasattr(self, 'dataset_chapter'):
            attempt('Панель датасетов', self.dataset_chapter.close)
        if hasattr(self, 'cursor'):
            attempt('Курсор', self.cursor.stop)
            self.cursor.deleteLater()
        if hasattr(self, 'overlay'):
            attempt('Плашка', self.overlay.dispose)
        if self.runtime is not None:
            attempt('Runtime', self.runtime.close)
        if hasattr(self, 'scene'):
            attempt('Capture timeline', self.selector.screen_capture_widget.clear_project_timeline)
            attempt('Canvas/history/voice', self.scene.close)
        if hasattr(self, 'cv_fixture'):
            attempt('CV options/history', self.cv_fixture.close)
        if hasattr(self, 'original_cv_layout'):
            attempt('CV layout', lambda: self.panel.layout_controller.restore(self.original_cv_layout, persist=True))
        if hasattr(self, 'original_profile'):
            attempt('Save profile', lambda: self.selector.action_handler.set_save_profile(self.original_profile, persist_user_settings=False))
        if hasattr(self, 'old_cv_options'):
            for name, checked in self.old_cv_options.items():
                attempt(name, lambda name=name, checked=checked: getattr(self.panel, name).setChecked(checked))
        if hasattr(self, 'original_language'):
            def restore_language():
                if not self.language_manager.change_language(self.original_language, persist=False):
                    raise RuntimeError('Не восстановлен язык интерфейса')
            attempt('Язык', restore_language)
        if hasattr(self, 'original_size'):
            attempt('Размер и состояние окна', lambda: self.selector.restoreGeometry(self.original_window_geometry))
            attempt('Вкладка', lambda: self.selector.capture_tabs.setCurrentWidget(self.original_tab))
        if hasattr(self, 'original_magnifier_enabled'):
            if hasattr(self, '_magnifier_source_connection'):
                attempt('Лупа: сигнал источника', lambda: QObject.disconnect(self._magnifier_source_connection))
            def restore_magnifier():
                manager = self.selector.ui_manager
                manager.toggle_magnifier(self.original_magnifier_enabled, persist=False)
                if manager.is_magnifier_visible() != self.original_magnifier_enabled:
                    raise RuntimeError('Не восстановлено исходное состояние лупы')
                self.metadata['magnifier_restored'] = True
            attempt('Лупа', restore_magnifier)
        if hasattr(self, 'save_context_snapshot'):
            attempt('Save context', self.save_context_snapshot.restore)
        if hasattr(self, 'cv_fixture'):
            # Layout and checkbox restoration can mark parameters dirty after
            # the fixture restored them. Return the original flag last.
            attempt('CV parameter edit state', self.cv_fixture.dirty_scope.restore)
        self.recordable_ready = False
        if self.cleanup_errors:
            self.finish_status = 'failed'
            self.finish_error = '; '.join(self.cleanup_errors)
        self._write_tour_report(self.finish_status)
        self.final_evidence.update(tour_report=str(self.output / 'tour-report.json'),
                                   tour_scope=self.parameters['scope'])
        if self.cleanup_errors:
            raise RuntimeError(self.finish_error)
