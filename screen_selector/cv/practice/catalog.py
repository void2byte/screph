"""Finite lessons referencing existing methods, task identities and bundled assets."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Exercise:
    guide_id: str
    task_id: str
    method_id: str
    training_image: str
    transfer_image: str
    comparison_keys: tuple[str, ...]
    rubric: tuple[str, str]
    initial_params: tuple[tuple[str, int], ...]
    changed_params: tuple[tuple[str, int], ...]
    revision: int = 1


EXERCISES = (
    Exercise("selector.cv.edges_intro", "cv.detect_edges_contours", "Edges", "camera", "coffee",
             ("threshold1", "threshold2"),
             ("useful_boundary_visible", "background_noise_acceptable"),
             (("threshold1", 90), ("threshold2", 220), ("blur", 3)),
             (("threshold1", 20), ("threshold2", 60))),
    Exercise("selector.cv.color_intro", "cv.segment_by_color", "Color", "coffee", "chelsea",
             ("h_min", "h_max", "s_min", "s_max", "v_min", "v_max"),
             ("target_color_retained", "background_excluded"),
             (("h_min", 0), ("h_max", 40), ("s_min", 0)), (("s_min", 100),)),
    # This teaches the mask preparation stage of the existing components task.
    Exercise("selector.cv.threshold_intro", "cv.find_components", "AdaptiveThreshold", "text", "clock",
             ("block_size", "c_value", "method", "invert"),
             ("useful_details_separated", "background_noise_acceptable"),
             (("block_size", 11), ("c_value", 2)), (("block_size", 31), ("c_value", 8))),
)
EXERCISE = EXERCISES[0]
GUIDE_IDS = tuple(item.guide_id for item in EXERCISES)


def get_exercise(guide_id: str = EXERCISE.guide_id) -> Exercise:
    for exercise in EXERCISES:
        if exercise.guide_id == guide_id:
            return exercise
    raise ValueError(f"Unknown CV practice: {guide_id}")
