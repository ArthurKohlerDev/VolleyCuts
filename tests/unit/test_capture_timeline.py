from dataclasses import replace

import pytest

from volleycuts.capture.timeline import Segment, Timeline, TimelineError


def segment(n, *, epoch="epoch1", start=None, codec="h264-aac"):
    start = float(n * 2 if start is None else start)
    return Segment(
        stream_id="stream1",
        broadcaster_id="11",
        epoch=epoch,
        sequence=n,
        start_pts=start,
        end_pts=start + 2,
        size=100,
        relative_path=f"{epoch}/{n}.ts",
        codec_signature=codec,
    )


def test_reserve_window_and_protect_oldest():
    timeline = Timeline()
    for n in range(3):
        timeline.append(segment(n))
    lease = timeline.reserve("epoch1", 1.0, 4.5)
    assert len(lease.segments) == 3
    with pytest.raises(TimelineError, match="reserved"):
        timeline.evict_oldest()
    timeline.release(lease)
    assert timeline.evict_oldest().sequence == 0
    with pytest.raises(TimelineError, match="invalid lease"):
        timeline.release(lease)


def test_releasing_same_lease_cannot_unpin_another_consumer():
    timeline = Timeline()
    timeline.append(segment(0))
    first = timeline.reserve("epoch1", 0, 1)
    second = timeline.reserve("epoch1", 0, 1)
    timeline.release(first)
    with pytest.raises(TimelineError):
        timeline.release(first)
    with pytest.raises(TimelineError):
        timeline.evict_oldest()
    timeline.release(second)
    assert timeline.evict_oldest().sequence == 0


def test_retention_respects_time_bytes_and_reservations():
    timeline = Timeline()
    for n in range(3):
        timeline.append(segment(n))
    removed = []
    lease = timeline.reserve("epoch1", 0, 1)
    with pytest.raises(TimelineError, match="reservation"):
        timeline.enforce_limits(max_seconds=4, max_bytes=200, remove=removed.append)
    assert not removed and len(timeline.snapshot()) == 3
    timeline.release(lease)
    assert timeline.enforce_limits(max_seconds=4, max_bytes=200, remove=removed.append) == tuple(
        removed
    )
    assert [item.sequence for item in removed] == [0]
    assert [item.sequence for item in timeline.snapshot()] == [1, 2]


def test_failed_removal_keeps_metadata():
    timeline = Timeline()
    timeline.append(segment(0))

    def failure(item):
        raise OSError("fictional disk error")

    with pytest.raises(OSError):
        timeline.enforce_limits(max_seconds=1, max_bytes=10, remove=failure)
    assert len(timeline.snapshot()) == 1


@pytest.mark.parametrize("kind", ["gap", "codec", "sequence", "unavailable"])
def test_reject_unavailable_or_discontinuous_window(kind):
    timeline = Timeline()
    timeline.append(segment(0))
    timeline.append(
        segment(
            2 if kind == "sequence" else 1,
            start=3 if kind == "gap" else 2,
            codec="changed" if kind == "codec" else "h264-aac",
        )
    )
    with pytest.raises(TimelineError):
        timeline.reserve("epoch1", 1, 8 if kind == "unavailable" else 3.5)


def test_epoch_isolation_and_reset():
    timeline = Timeline()
    timeline.append(segment(0))
    timeline.append(segment(0, epoch="epoch2"))
    assert timeline.reserve("epoch2", 0, 1).segments[0].epoch == "epoch2"
    with pytest.raises(TimelineError):
        timeline.append(segment(1))


def test_epoch_continues_after_complete_eviction_but_cannot_be_reused():
    timeline = Timeline()
    timeline.append(segment(0))
    timeline.evict_oldest()
    timeline.append(segment(1))
    timeline.evict_oldest()
    timeline.append(segment(0, epoch="epoch2"))
    timeline.evict_oldest()
    with pytest.raises(TimelineError):
        timeline.append(segment(2))


def test_segment_validation_and_identity_change():
    with pytest.raises(TimelineError):
        replace(segment(0), end_pts=float("nan"))
    timeline = Timeline()
    timeline.append(segment(0))
    with pytest.raises(TimelineError):
        timeline.append(replace(segment(1), stream_id="stream2"))


def test_start_inside_validated_internal_boundary_reserves_predecessor():
    timeline = Timeline()
    timeline.append(segment(0))
    timeline.append(segment(1, start=2.000666))
    lease = timeline.reserve("epoch1", 2.000333, 3)
    assert [item.sequence for item in lease.segments] == [0, 1]
    with pytest.raises(TimelineError, match="reserved"):
        timeline.evict_oldest()
    timeline.release(lease)


def test_start_inside_real_gap_is_rejected():
    timeline = Timeline()
    timeline.append(segment(0))
    timeline.append(segment(1, start=2.2))
    with pytest.raises(TimelineError, match="discontinuity"):
        timeline.reserve("epoch1", 2.05, 3)
