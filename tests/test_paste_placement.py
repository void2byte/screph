"""Paste lands at the pointer and never exactly over an existing frame."""

from screen_selector.selector.domain.paste_placement import (
    PASTE_NUDGE_PX,
    paste_offset,
    union_bounds,
)


def _occupied(*bounds, copied=((10, 10, 40, 40),)):
    taken = set(bounds)

    def check(dx, dy):
        return any(
            (left + dx, top + dy, right + dx, bottom + dy) in taken
            for left, top, right, bottom in copied
        )

    return check


def test_union_centre_goes_to_the_pointer_in_whole_pixels():
    copied = ((10, 10, 40, 40), (50, 20, 60, 30))
    assert union_bounds(copied) == (10, 10, 60, 40)
    # Union centre (35, 25) moves to the pointer; half pixels are rounded.
    assert paste_offset(copied, anchor=(200.4, 150.6)) == (165.0, 126.0)


def test_pointer_near_the_image_edge_keeps_the_copy_inside_the_image():
    copied = ((10, 10, 40, 40),)
    assert paste_offset(copied, anchor=(198, 2), image_size=(200, 100)) == (160.0, -10.0)


def test_without_collision_the_copy_keeps_its_coordinates():
    assert paste_offset(((10, 10, 40, 40),), occupied=_occupied((0, 0, 5, 5))) == (0, 0)


def test_copy_over_its_original_steps_right_and_down_and_cascades():
    original = (10, 10, 40, 40)
    assert paste_offset((original,), occupied=_occupied(original)) == (
        PASTE_NUDGE_PX,
        PASTE_NUDGE_PX,
    )
    earlier_paste = (15, 15, 45, 45)
    assert paste_offset(
        (original,), occupied=_occupied(original, earlier_paste)
    ) == (10, 10)


def test_copy_at_the_image_border_steps_to_the_other_side():
    original = (60, 70, 100, 100)
    dx, dy = paste_offset(
        (original,),
        image_size=(100, 100),
        occupied=_occupied(original, copied=(original,)),
    )
    assert (dx, dy) == (-PASTE_NUDGE_PX, -PASTE_NUDGE_PX)
    # Room on the left/top only for one axis: the other keeps its step.
    original = (0, 70, 40, 100)
    assert paste_offset(
        (original,),
        image_size=(100, 100),
        occupied=_occupied(original, copied=(original,)),
    ) == (PASTE_NUDGE_PX, -PASTE_NUDGE_PX)


def test_pointer_exactly_over_the_original_centre_still_steps_aside():
    original = (10, 10, 40, 40)
    assert paste_offset(
        (original,), anchor=(25, 25), occupied=_occupied(original)
    ) == (PASTE_NUDGE_PX, PASTE_NUDGE_PX)
