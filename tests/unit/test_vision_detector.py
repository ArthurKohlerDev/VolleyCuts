from dataclasses import replace

import pytest
from pydantic import ValidationError

from volleycuts.vision.detectors import VisualDetector
from volleycuts.vision.models import Frame, Region, Preprocess, initial_profiles


def frame(index, **overrides):
    return replace(
        Frame(
            "synthetic",
            "stream",
            "a" * 32,
            "group",
            index // 6 + 1,
            index // 6,
            index,
            index / 3,
            640,
            360,
            b"",
        ),
        **overrides,
    )


def observation(a, b, confidence=0.96):
    return [
        {"id": identifier, "value": value, "confidence": confidence, "accepted": value is not None}
        for identifier, value in (("team-a", a), ("team-b", b))
    ]


def baseline(detector, score=(10, 8)):
    assert all(not detector.observe(frame(i), observation(*score)) for i in range(3))


def test_score_change_uses_first_observation_and_deduplicates():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    events = []
    for i in range(3, 30):
        events.extend(detector.observe(frame(i), observation(11, 8)))
    assert len(events) == 1
    assert events[0].type == "SCORE_CHANGED" and events[0].pts == 1.0
    assert events[0].evidence["previous"] == [10, 8]
    assert events[0].evidence["current"] == [11, 8]
    assert events[0].confidence == 0.96


@pytest.mark.parametrize("score", [(12, 8), (9, 8), (11, 9), (999, 8)])
def test_implausible_or_out_of_bounds_scores_do_not_emit(score):
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    assert all(not detector.observe(frame(i), observation(*score)) for i in range(3, 15))
    assert detector.baseline == (None if score[0] == 999 else (10, 8))


def test_reset_is_distinct_from_a_point():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    events = []
    for i in range(3, 9):
        events.extend(detector.observe(frame(i), observation(0, 0)))
    assert len(events) == 1 and events[0].type == "SCORE_CHANGED"
    assert events[0].evidence["change_kind"] == "RESET"


def test_menu_and_missing_ocr_reestablish_baseline_without_fictitious_score():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    assert all(not detector.observe(frame(i), observation(None, None)) for i in range(3, 14))
    assert all(not detector.observe(frame(i), observation(20, 19)) for i in range(14, 17))
    assert detector.baseline == (20, 19)


def test_low_confidence_and_single_frame_error_break_confirmation():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    assert not detector.observe(frame(3), observation(11, 8))
    assert not detector.observe(frame(4), observation(11, 8, 0.2))
    assert not detector.observe(frame(5), observation(11, 8))
    assert not detector.observe(frame(6), observation(11, 8))
    events = detector.observe(frame(7), observation(11, 8))
    assert len(events) == 1 and events[0].pts == 5 / 3
    assert detector.observe(frame(7), observation(12, 8)) == []


@pytest.mark.parametrize("field", ["stream_id", "epoch", "timeline_group", "broadcaster_id"])
def test_new_media_context_resets_score_state(field):
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    assert all(
        not detector.observe(frame(i, **{field: "different"}), observation(11, 8))
        for i in range(3, 6)
    )


def test_large_media_gap_does_not_bridge_a_score_change():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector)
    assert all(
        not detector.observe(frame(i, pts=10 + i / 3), observation(11, 8)) for i in range(3, 6)
    )


@pytest.mark.parametrize(
    "change",
    [
        {"x": 0.95, "width": 0.2},
        {"width": 0},
        {"y": -1},
        {"minimum": 20, "maximum": 10},
        {"detector": "color_marker"},
    ],
)
def test_invalid_regions_are_rejected(change):
    values = dict(id="score", name="Test", x=0.1, y=0.1, width=0.2, height=0.2)
    with pytest.raises(ValidationError):
        Region(**{**values, **change})


def test_invalid_color_mask_rejected():
    with pytest.raises(ValidationError):
        Preprocess(hsv_lower=(0, 0, 0), hsv_upper=(200, 255, 255))


def test_just_volleyball_has_no_invented_hud_coordinates():
    game = initial_profiles()[0]
    assert game.id == "just-volleyball" and game.regions == []
    assert game.calibration == "UNCALIBRATED"


def test_marker_confirmation_and_rearming():
    detector = VisualDetector(initial_profiles()[1])
    present = {"id": "marker", "accepted": True, "present": True, "confidence": 1.0}
    events = []
    for i in range(6):
        events.extend(detector.observe(frame(i), [present]))
    assert len(events) == 1 and events[0].type == "VISUAL_MARKER" and events[0].pts == 0
    detector.observe(frame(6), [])
    assert all(not detector.observe(frame(i), [present]) for i in range(7, 10))
    for i in range(10, 13):
        detector.observe(frame(i), [])
    events = []
    for i in range(13, 16):
        events.extend(detector.observe(frame(i), [present]))
    assert len(events) == 1 and events[0].pts == 13 / 3


@pytest.mark.parametrize("after", [(3, 1), (4, 0)])
def test_short_realistic_animation_keeps_reference_and_emits_once(after):
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    # 7 missing samples: 2.33 s at 3 FPS, return 2.67 s after last valid sample.
    for i in range(3, 10):
        assert detector.observe(frame(i), observation(None, None)) == []
    events = []
    for i in range(10, 18):
        events.extend(detector.observe(frame(i), observation(*after)))
    assert len(events) == 1
    assert events[0].type == "SCORE_CHANGED"
    assert events[0].evidence["previous"] == [3, 0]
    assert events[0].evidence["current"] == list(after)
    assert events[0].pts == 10 / 3


def test_stable_score_after_short_occlusion_emits_nothing():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    for i in range(3, 10):
        assert not detector.observe(frame(i), observation(None, None))
    for i in range(10, 20):
        assert not detector.observe(frame(i), observation(3, 0))


def test_long_occlusion_restarts_reference_without_emitting():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    for i in range(3, 14):
        assert not detector.observe(frame(i), observation(None, None))
    for i in range(14, 20):
        assert not detector.observe(frame(i), observation(3, 1))
    assert detector.baseline == (3, 1)


def test_expiry_checks_valid_return_even_without_intermediate_missing_frames():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    # Consecutive accepted frames are less than the separate 3s frame-gap limit.
    assert not detector.observe(frame(3, pts=3.0), observation(None, None))
    for i in range(4, 7):
        assert not detector.observe(frame(i, pts=3.7 + (i - 4) / 3), observation(3, 1))
    assert detector.baseline == (3, 1)


def test_reset_after_short_occlusion_remains_distinct():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 1))
    for i in range(3, 10):
        assert not detector.observe(frame(i), observation(None, None))
    events = []
    for i in range(10, 13):
        events.extend(detector.observe(frame(i), observation(0, 0)))
    assert len(events) == 1 and events[0].evidence["change_kind"] == "RESET"


def test_boundary_is_based_on_pts_not_frame_count():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    for i in range(3, 10):
        assert not detector.observe(frame(i, pts=0.7 + (i - 3) * 0.1), observation(None, None))
    for i in range(10, 13):
        events = detector.observe(frame(i, pts=1.5 + (i - 10) * 0.1), observation(3, 1))
    assert len(events) == 1


def test_reference_diagnostics_are_fixed_and_sanitized(caplog, monkeypatch):
    import logging

    logger = logging.getLogger("volleycuts")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", True)
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    with caplog.at_level(logging.INFO, logger="volleycuts"):
        detector.observe(frame(3), observation(None, None))
        detector.observe(frame(4), observation(3, 0))
        for i in range(5, 16):
            detector.observe(frame(i), observation(None, None))
    assert [record.message for record in caplog.records] == [
        "Vision score reference resumed",
        "Vision score reference expired",
    ]


@pytest.mark.parametrize("field", ["stream_id", "epoch", "timeline_group", "broadcaster_id"])
def test_context_change_during_occlusion_never_bridges_score(field):
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    for i in range(3, 7):
        assert not detector.observe(frame(i), observation(None, None))
    for i in range(7, 12):
        assert not detector.observe(frame(i, **{field: "new"}), observation(3, 1))
    assert detector.baseline == (3, 1)


def test_exact_three_second_boundary_and_later_expiry():
    detector = VisualDetector(initial_profiles()[1])
    baseline(detector, (3, 0))
    detector.observe(frame(3, pts=2.0), observation(None, None))
    # Last valid score was at 2/3; 11/3 is exactly three seconds later.
    assert not detector.observe(frame(4, pts=11 / 3), observation(3, 1))
    assert not detector.observe(frame(5, pts=4.0), observation(3, 1))
    events = detector.observe(frame(6, pts=13 / 3), observation(3, 1))
    assert len(events) == 1

    other = VisualDetector(initial_profiles()[1])
    baseline(other, (3, 0))
    other.observe(frame(3, pts=2.0), observation(None, None))
    for i in range(4, 7):
        assert not other.observe(frame(i, pts=3.68 + (i - 4) / 3), observation(3, 1))
    assert other.baseline == (3, 1)
