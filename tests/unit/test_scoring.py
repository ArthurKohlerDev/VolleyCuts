"""Deterministic policies for the offline score prototype (no real data)."""

import csv
import math
from dataclasses import replace

import pytest

from volleycuts.scoring.engine import (
    ScoreSignal,
    Weights,
    build_candidates,
    classification,
    clip_window,
    score_signal,
    select_candidates,
)
from volleycuts.scoring.offline import load_h064, outside_git
from volleycuts.vision.models import VisualEvent


def signal(pts=50.0, **kwargs):
    return replace(
        ScoreSignal(str(pts), ("stream", "epoch", "group"), pts, (3, 0), (3, 1), True), **kwargs
    )


@pytest.mark.parametrize(
    "score,label",
    [
        (0, "ignorar"),
        (39, "ignorar"),
        (40, "regular"),
        (59, "regular"),
        (60, "bom"),
        (79, "bom"),
        (80, "excelente"),
        (94, "excelente"),
        (95, "destaque"),
        (100, "destaque"),
    ],
)
def test_documented_bands(score, label):
    assert classification(score) == label


def test_missing_evidence_is_not_manufactured():
    score, reasons = score_signal(signal())
    assert score == 40
    assert sum("indisponivel" in r for r in reasons) == 3
    assert not any("POINT_SCORED" in r for r in reasons)


def test_reliability_weights_and_penalties_are_explainable():
    rich = signal(confidence=0.9, stable_before=2, stable_after=1)
    assert score_signal(rich)[0] == 73
    assert score_signal(replace(rich, warning=True), nearby=True)[0] == 48
    assert score_signal(signal(current=(0, 0)))[0] == 5
    assert score_signal(signal(current=(3, 5)))[0] == 15
    assert score_signal(rich, weights=Weights(confirmed=100))[0] == 100


@pytest.mark.parametrize("pts", [math.nan, math.inf, -1])
def test_invalid_pts_rejected(pts):
    with pytest.raises(ValueError):
        signal(pts)


def test_visual_contract_preserves_context_confidence_and_identity():
    event = VisualEvent(
        id="visual",
        type="SCORE_CHANGED",
        broadcaster_id="b",
        stream_id="s",
        epoch="e",
        timeline_group="g",
        pts=50,
        confidence=0.85,
        source="vision.score",
        detector_version="vision-1.0",
        evidence={"previous": [3, 0], "current": [3, 1]},
    )
    s = ScoreSignal.from_event(event)
    assert (s.id, s.context, s.confidence, s.confirmed) == (
        "visual",
        ("b", "s", "e", "g"),
        0.85,
        True,
    )
    with pytest.raises(ValueError):
        ScoreSignal.from_event(event.model_copy(update={"type": "VISUAL_MARKER"}))


def test_replays_and_semantic_duplicates_do_not_duplicate_groups():
    s = signal()
    groups, count = build_candidates([s, s, replace(s, id="replay")], 300)
    assert (len(groups), count, len(groups[0].signals)) == (1, 2, 1)
    with pytest.raises(ValueError):
        build_candidates([s, replace(s, pts=60)], 300)
    with pytest.raises(ValueError):
        build_candidates([s, replace(s, id="replay"), replace(s, id="replay", pts=60)], 300)


def test_grouping_does_not_chain_beyond_clip_or_cross_context():
    rows = [signal(t) for t in (30, 40, 50, 60)]
    rows += [signal(41, context=("different_epoch",))]
    groups, _ = build_candidates(rows, 300)
    assert sorted(len(c.signals) for c in groups) == [1, 1, 3]
    for c in groups:
        assert all(c.start <= s.pts <= c.end for s in c.signals)
    assert build_candidates([signal(confirmed=False)], 300)[0] == []


@pytest.mark.parametrize(
    "first,last,duration,expected",
    [
        (2, 2, 100, (0, 30)),
        (90, 98, 100, (70, 100)),
        (4, 4, 5, (0, 5)),
        (40, 60, 100, (35, 65)),
    ],
)
def test_window_keeps_all_events_and_stays_in_media(first, last, duration, expected):
    assert clip_window(first, last, duration) == expected


def test_selection_is_ranked_bounded_nonoverlapping_and_explicitly_experimental():
    groups, _ = build_candidates([signal(t) for t in (40, 65, 110, 160)], 300)
    assert select_candidates(groups) == []
    selected = select_candidates(list(reversed(groups)), limit=2, experimental=True)
    assert [c.start for c in selected] == [15, 85]
    assert all(a.end <= b.start for a, b in zip(selected, selected[1:]))
    with pytest.raises(ValueError):
        select_candidates(groups, limit=11)


def test_csv_import_ignores_human_columns_and_preserves_unknown_evidence(tmp_path):
    path = tmp_path / "export.csv"
    row = {
        "trecho": "eval",
        "primeira_leitura_s": "30",
        "confirmacao_s": "30.667",
        "anterior": "[3,0]",
        "atual": "[3,1]",
        "tipo": "INCREMENT",
        "confirmado_humano": "sim",
    }
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
    imported = load_h064(path, [(20, 40)])
    assert len(imported) == 1
    assert imported[0].confidence is None
    assert imported[0].stable_before is None
    assert load_h064(path, [(40, 60)]) == []
    (tmp_path / ".git").write_text("gitdir: test")
    assert not outside_git(tmp_path / "output")


def test_group_reliability_does_not_hide_suspect_members():
    groups, _ = build_candidates([signal(30, warning=True), signal(40), signal(43)], 100)
    assert groups[0].score == 15
    assert any("alerta_em_outro" in r for r in groups[0].reasons)
    assert any("proximo" in r for r in groups[0].reasons)


def test_local_indexes_show_human_readable_times_and_preserve_review_status(tmp_path):
    import json
    from dataclasses import asdict
    from volleycuts.scoring.offline import vod_time, write_indexes

    assert vod_time(5290.667) == "01:28:10.667"
    report = {
        "human_validated": False,
        "clips": [
            {
                "rank": 1,
                "filename": "test.mp4",
                "start": 5265.667,
                "end": 5295.667,
                "duration": 30,
                "previous": [3, 0],
                "current": [3, 1],
                "score": 40,
                "classification": "regular",
                "experimental": True,
                "reasons": ["unknown:no_bonus"],
                "state": "SUCCEEDED",
                "events": [asdict(signal(5290.667))],
            }
        ],
    }
    write_indexes(tmp_path, report)
    assert (
        json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["human_validated"]
        is False
    )
    assert "01:27:45.667" in (tmp_path / "biblioteca.html").read_text(encoding="utf-8")
    assert "event_times" in (tmp_path / "index.csv").read_text(encoding="utf-8-sig")
