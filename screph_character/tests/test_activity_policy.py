"""Action time drives relocation; idle pointer position cannot create work."""

import pytest

from screph_character.activity_policy import ActivityPolicy
from screph_character.robot_interactions.geometry import Point, Rect


LEFT = Rect(20, 30, 40, 50)
NEAR_LEFT = Rect(65, 35, 85, 55)
RIGHT = Rect(600, 30, 620, 50)
BOUNDS = Rect(0, 0, 1000, 700)


def test_long_action_qualifies_while_active_without_update_or_heartbeat():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("long-search", RIGHT, 0.)
    assert policy.decision(3.) is None
    proposal = policy.decision(3.01, Point(30, 40))
    assert proposal is not None
    assert proposal.key == "long-search"
    assert proposal.region == RIGHT
    assert proposal.active_seconds == pytest.approx(3.01)


def test_far_actions_jumping_every_two_seconds_never_accumulate():
    policy = ActivityPolicy(bounds=BOUNDS)
    for index in range(12):
        now = index * 2.
        policy.begin(index, LEFT if index % 2 == 0 else RIGHT, now)
        assert policy.decision(now + 2.) is None
        policy.end(index, now + 2.)


def test_nearby_successive_actions_accumulate_only_work_across_short_gaps():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("first", LEFT, 0.)
    policy.end("first", 1.8)
    assert policy.decision(2.3) is None
    policy.begin("second", NEAR_LEFT, 2.3)
    assert policy.decision(3.5) is None  # 1.8 + 1.2 == 3 actual seconds.
    proposal = policy.decision(3.6)
    assert proposal is not None
    assert proposal.region == NEAR_LEFT
    assert proposal.active_seconds == pytest.approx(3.1)


def test_idle_pointer_updates_never_open_an_action():
    policy = ActivityPolicy(bounds=BOUNDS)
    for now in (0., 2., 4., 100.):
        assert not policy.update("cursor", RIGHT, now)
        assert policy.decision(now, Point(30, 40)) is None
    assert policy.active_count == 0
    assert policy.active_seconds == 0


def test_end_drops_proposal_and_long_idle_gap_expires_previous_dwell():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("first", RIGHT, 0.)
    old = policy.decision(3.1)
    policy.end("first", 3.2)
    assert policy.decision(3.3) is None
    assert not policy.commit(old, 3.3)
    policy.begin("second", RIGHT, 4.1)
    assert policy.decision(7.1) is None
    assert policy.decision(7.2).active_seconds == pytest.approx(3.1)


def test_short_idle_after_qualified_work_cannot_move_until_actual_work_resumes():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", RIGHT, 0.)
    policy.end("one", 3.2)
    assert policy.decision(3.3) is None
    policy.begin("two", RIGHT, 3.4)
    assert policy.decision(3.4) is not None


def test_supplied_active_clock_freezes_dwell_during_a_pause():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("search", RIGHT, 0.)
    assert policy.decision(2.) is None
    for _ in range(50):  # Arbitrary wall time passes; active time stays frozen.
        assert policy.decision(2.) is None
    assert policy.active_seconds == pytest.approx(2.)
    assert policy.decision(3.1) is not None


def test_actions_moving_widely_inside_one_quarter_share_dwell_then_stay_put():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("drag", LEFT, 0.)
    for index in range(1, 10):
        shifted = Rect(20 + index * 30, 30, 40 + index * 30, 50)
        policy.update("drag", shifted, float(index))
        proposal = policy.decision(float(index))
        if index == 4:
            assert proposal is not None
            assert proposal.quadrant == (0, 0)
            assert policy.commit(proposal, float(index))
        else:
            assert proposal is None


def test_commit_consumes_area_and_relocation_interval_rechecks_live_activity():
    policy = ActivityPolicy(bounds=BOUNDS, min_relocation_interval=6.)
    policy.begin("one", LEFT, 0.)
    assert not policy.commit(None, 0.)
    proposal = policy.decision(3.1)
    assert policy.decision(3.2) is proposal
    assert policy.commit(proposal, 3.2)
    assert not policy.commit(proposal, 3.2)
    assert policy.decision(9.3) is None  # Same serviced area never repeats.
    policy.end("one", 9.3)
    policy.begin("two", RIGHT, 9.3)
    second = policy.decision(12.4)
    assert second is not None
    assert policy.commit(second, 12.4)
    policy.end("two", 12.4)
    policy.begin("three", LEFT, 12.4)
    assert policy.decision(15.5) is None
    policy.end("three", 15.6)
    assert policy.decision(20.) is None  # No delayed/queued move after END.
    policy.begin("four", LEFT, 20.)
    assert policy.decision(23.) is None
    assert policy.decision(23.1) is not None


def test_cooldown_allows_a_still_active_far_action_after_interval():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", LEFT, 0.)
    assert policy.commit(policy.decision(3.1), 3.1)
    policy.end("one", 3.1)
    policy.begin("two", RIGHT, 3.1)
    assert policy.decision(6.2) is None
    assert policy.decision(9.1) is not None


def test_current_quarter_suppresses_travel_even_far_from_target():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", RIGHT, 0.)
    assert policy.decision(4., Point(950, 300)) is None
    assert policy.attention_quadrant == (1, 0)
    policy.update("one", Rect(700, 200, 720, 220), 10.)
    assert policy.decision(10., Point(950, 300)) is None


def test_proximity_mode_responds_immediately_to_semantic_work_in_the_same_quarter():
    policy = ActivityPolicy(bounds=BOUNDS, proximity_fraction=.2)
    policy.begin("click", RIGHT, 0.)
    proposal = policy.decision(0., Point(950, 300))
    assert proposal is not None
    assert proposal.proximity_region == Rect(410, -100, 810, 180)
    assert policy.commit(proposal, 0.)
    assert policy.decision(.01, Point(700, 100)) is None
    policy.update("click", Rect(900, 280, 920, 300), .02)
    assert policy.decision(.02, Point(610, 40)) is not None
    policy.end("click", .03)
    assert policy.decision(100., Point(610, 40)) is None


def test_region_change_invalidates_old_proposal_and_earns_new_dwell():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", LEFT, 0.)
    old = policy.decision(3.1)
    assert policy.update("one", RIGHT, 3.2)
    assert not policy.commit(old, 3.2)
    assert policy.decision(6.2) is None
    assert policy.decision(6.3).region == RIGHT


def test_nested_scope_owns_attention_without_double_counting_or_stealing():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("outer", LEFT, 0.)
    policy.begin("inner", RIGHT, 1.)
    policy.update("outer", NEAR_LEFT, 2.)
    assert policy.decision(3.) is None
    policy.end("inner", 3.)
    assert policy.decision(6.) is None
    assert policy.decision(6.1).key == "outer"


def test_scope_state_is_bounded_and_unknown_end_does_not_stop_newest():
    policy = ActivityPolicy(bounds=BOUNDS, max_scopes=2)
    policy.begin("oldest", LEFT, 0.)
    policy.begin("older", LEFT, .1)
    policy.begin("newest", RIGHT, .2)
    assert policy.active_count == 2
    policy.end("oldest", .3)
    policy.end("unknown", .4)
    assert policy.decision(3.3).key == "newest"


def test_host_reset_drops_scopes_proposals_cooldown_and_time_origin():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("old-host", RIGHT, 100.)
    old = policy.decision(104.)
    policy.reset()
    assert policy.active_count == 0
    assert not policy.commit(old, 0.)
    policy.begin("new-host", RIGHT, 0.)
    assert policy.decision(3.) is None
    assert policy.decision(3.1) is not None


def test_scene_clear_preserves_attention_and_cooldown_but_requires_new_work():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("first-scene", RIGHT, 0.)
    assert policy.commit(policy.decision(3.1), 3.1)
    policy.clear_scopes(3.2)
    assert policy.active_count == 0
    assert policy.active_seconds == 0
    assert policy.attention_quadrant == (1, 0)
    policy.begin("same-quarter", Rect(900, 250, 920, 270), 3.2)
    assert policy.decision(10.) is None
    policy.clear_scopes(10.)
    policy.begin("new-quarter", LEFT, 10.)
    assert policy.decision(13.) is None
    assert policy.commit(policy.decision(13.1), 13.1)
    policy.clear_scopes(13.2)
    policy.begin("return", RIGHT, 13.2)
    assert policy.decision(16.3) is None  # New scene cannot bypass six-second cooldown.
    assert policy.decision(19.2) is not None


def test_dividing_line_hysteresis_ignores_small_seam_jitter():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("drag", Rect(470, 100, 490, 120), 0.)
    for now, x in ((1., 505), (2., 492), (3.1, 510)):
        policy.update("drag", Rect(x - 5, 100, x + 5, 120), now)
    proposal = policy.decision(3.1)
    assert proposal.quadrant == (0, 0)
    policy.update("drag", RIGHT, 3.2)
    assert not policy.commit(proposal, 3.2)
    assert policy.decision(6.2) is None
    assert policy.decision(6.3).quadrant == (1, 0)


def test_bounds_resize_reclassifies_work_and_invalidates_old_proposal():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("work", RIGHT, 0.)
    old = policy.decision(3.1)
    policy.set_bounds(Rect(0, 0, 1400, 700), 3.2)
    assert not policy.commit(old, 3.2)
    assert policy.decision(6.2) is None
    new = policy.decision(6.3)
    assert new.quadrant == (0, 0)
    assert new.quadrant_region == Rect(0, 0, 700, 350)


def test_serviced_quarter_does_not_repeat_after_long_idle_gap():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", RIGHT, 0.)
    assert policy.commit(policy.decision(3.1), 3.1)
    policy.end("one", 3.2)
    policy.begin("later", Rect(900, 250, 920, 270), 50.)
    assert policy.decision(54.) is None


def test_cancelled_or_superseded_trip_can_return_to_work_after_cooldown():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("work", RIGHT, 0.)
    assert policy.commit(policy.decision(3.1, Point(100, 100)), 3.1)
    assert policy.decision(4., Point(100, 100)) is None
    assert policy.attention_quadrant == (0, 0)
    proposal = policy.decision(9.2, Point(100, 100))
    assert proposal is not None
    assert policy.commit(proposal, 9.2)
    assert policy.decision(20., Point(900, 100)) is None


@pytest.mark.parametrize("bad_time", [float("nan"), float("inf"), -1.])
def test_invalid_clock_is_rejected_without_mutating_activity(bad_time):
    policy = ActivityPolicy(bounds=BOUNDS)
    with pytest.raises(ValueError):
        policy.begin("bad", RIGHT, bad_time)
    assert policy.active_count == 0
    policy.begin("good", RIGHT, 0.)
    assert policy.decision(3.1) is not None


def test_backwards_clock_requires_an_explicit_reset():
    policy = ActivityPolicy(bounds=BOUNDS)
    policy.begin("one", RIGHT, 2.)
    with pytest.raises(ValueError, match="monotonic"):
        policy.end("one", 1.)
    assert policy.active_count == 1


@pytest.mark.parametrize("region", [Rect(2, 0, 1, 1), Rect(0, 2, 1, 1),
                                    Rect(float("nan"), 0, 1, 1)])
def test_invalid_region_is_rejected(region):
    policy = ActivityPolicy(bounds=BOUNDS)
    with pytest.raises(ValueError, match="bounds"):
        policy.begin("one", region, 0.)
    assert policy.active_count == 0
