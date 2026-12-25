"""Sequential frame checks through the ordinary immutable CV worker contract."""
from dataclasses import replace
import hashlib
import json

from threading import Lock

from screen_selector.capture.application.temporal_reader import TemporalReadSpec
from screen_selector.cv.async_ops.processing import execute_cv_apply_request, readonly_image_snapshot
from screen_selector.cv.methods.core.types import is_problem_status
from screen_selector.cv.result_store.execution_recipe import CVExecutionLineage


class TrialWorkLifetime:
    """Drain file users before removing the session, even if UI callbacks vanish."""
    def __init__(self, store):
        self.store, self.lock, self.active, self.closed = store, Lock(), 0, False

    def execute(self, work, token):
        with self.lock:
            if self.closed:
                token.checkpoint()
                raise RuntimeError("Trial owner is closed")
            self.active += 1
        try:
            token.checkpoint()
            return work(token)
        finally:
            with self.lock:
                self.active -= 1
                if self.closed and not self.active:
                    self.store.close()

    def close(self):
        with self.lock:
            self.closed = True
            if not self.active:
                self.store.close()


def frame_request(template, packet, run_id, frame_index):
    image = packet.image
    if image is None or image.size == 0:
        raise ValueError("Frame has no decoded image")
    if image.nbytes > 128 * 1024 * 1024:
        raise ValueError("Frame exceeds the 128 MiB input budget")
    source_shape = tuple(image.shape)
    raw_digest = hashlib.sha256(image.tobytes()).hexdigest()
    if template.is_full_image:
        rect = (0., 0., float(image.shape[1]), float(image.shape[0]))
    else:
        x, y, width, height = template.roi_rect
        if any(value != int(value) for value in (x, y, width, height)):
            raise ValueError("Trial ROI requires integer source-pixel coordinates")
        x, y, width, height = map(int, (x, y, width, height))
        if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.shape[1] or y + height > image.shape[0]:
            raise ValueError("The frozen ROI does not fit this frame")
        rect = template.roi_rect
        image = image[y:y + height, x:x + width]
    image = readonly_image_snapshot(image)
    ref = packet.source_frame_ref.to_dict()
    source_ref = "capture-frame:" + hashlib.sha256(json.dumps(ref, sort_keys=True).encode()).hexdigest()
    digest = hashlib.sha256(image.tobytes()).hexdigest()
    recipe = template.execution_recipe()
    lineage = CVExecutionLineage(source_ref, 0, 0)
    inputs = tuple(replace(value, source_ref=source_ref, source_revision=0, context_revision=0,
                           shape=tuple(image.shape), dtype=str(image.dtype), color_space="BGR",
                           pixel_format=f"{image.dtype}x{image.shape[2] if image.ndim == 3 else 1}") for value in recipe.inputs)
    recipe = replace(recipe, recipe_id=f"frame-trial:{run_id}:{frame_index}", lineage=lineage, inputs=inputs,
                     execution_settings={**dict(recipe.execution_settings), "frame_trial": {
                         "source": ref, "frame_index": frame_index, "input_sha256": digest,
                         "raw_input_sha256": raw_digest,
                         "roi_rect": list(rect), "source_shape": list(source_shape)}})
    return replace(template, image=image, roi_rect=rect, execution_recipe_json=json.dumps(recipe.to_dict()),
                   execution_recipe_hash=recipe.recipe_hash, input_token_json="",
                   roi_shape_mask=None, force_save=False, auto_save_on_apply=False,
                   persistence_admission=None, series_target_element_id="", series_replace_image_path="",
                   save_mask_as_new=False)


def run_frames(template, snapshot, reader, store, run_id, token, progress, *, roi_rects=None):
    """Own the reader and native frame values until cancellation has drained."""
    from runtime.qt_jobs import JobRequest, JobCancelled, JobDeadlineExceeded
    import time

    state = "failed"
    try:
        reader.open(TemporalReadSpec(snapshot, reader.implementation_id, "BGR"))
        errors = 0
        for entry in snapshot.entries:
            token.checkpoint()
            index = entry.timeline_placement.timeline_frame_index
            packet = reader.read_next()
            token.checkpoint()
            if packet is None or packet.source_frame_ref != entry.source_frame_ref:
                raise ValueError("Capture reader returned a different frozen frame")
            if not packet.has_image:
                stored = store.write_frame(run_id, index, status="failed", error=packet.gap.message if packet.gap else "Missing frame",
                                  source=entry.source_frame_ref.to_dict(), image=None)
                errors += 1
            else:
                try:
                    ref = packet.source_frame_ref
                    frame_ref = f"{ref.asset_id}@{ref.asset_revision_id}:{'' if ref.source_frame_ordinal is None else ref.source_frame_ordinal}"
                    rect = (roi_rects or {}).get(frame_ref)
                    frame_template = replace(template, roi_rect=rect) if rect is not None else template
                    request = frame_request(frame_template, packet, run_id, index)
                except ValueError as exc:
                    stored = store.write_frame(run_id, index, status="failed", error=str(exc),
                                      source=entry.source_frame_ref.to_dict(), image=None)
                    errors += 1
                else:
                    job = JobRequest(run_id, "cv_frame_trial", 0, request.context_revision, time.monotonic(), None)
                    try:
                        result = execute_cv_apply_request(job, token, request)
                    except (JobCancelled, JobDeadlineExceeded):
                        raise
                    except Exception as exc:
                        store.write_frame(run_id, index, image=None, status="failed", error=str(exc),
                                          source=entry.source_frame_ref.to_dict())
                        raise
                    failed = is_problem_status(result.frame.normalized_status())
                    error = "; ".join(issue.message for issue in result.frame.normalized_issues()) if failed else ""
                    text = str(getattr(result.frame, "text", "") or "")
                    values = getattr(result.frame, "values", None)
                    if values is not None:
                        text = (text + "\n" + str(values))[:32000]
                    stored = store.write_frame(run_id, index, image=result.frame.preview_qimg, text=text[:32000],
                                      result=result,
                                      status="failed" if failed else "completed", error=error,
                                      elapsed_ms=result.duration_ms,
                                      source={**entry.source_frame_ref.to_dict(), "execution_recipe": request.execution_recipe().to_dict()})
                    errors += int(failed)
                    del result, request
            del packet
            progress(run_id, index, entry.sequence_number + 1, len(snapshot.entries), stored)
        state = "partial" if errors else "completed"
    finally:
        reader.close("frame_trial_finished")
        if token.is_cancelled:
            state = "cancelled"
        store.finish_run(run_id, state)
    return store.read_run(run_id)
