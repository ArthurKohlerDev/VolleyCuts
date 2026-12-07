"""Bounded, interpretable snapshots used by the local feedback model.

The snapshot keeps only observed evidence. Missing visual/audio data is marked as
unavailable instead of being treated as proof of quality, and OCR confidence is
never converted into sports quality.
"""

from __future__ import annotations

import math

FEATURE_VERSION = 2
LEGACY_FEATURE_VERSION = 1
ADJUSTMENT_SCALE = 20.0

CATEGORY_VALUES = (
    "BOM_RALLY",
    "PONTO_RELEVANTE",
    "SEM_ACAO",
    "PLACAR_ERRADO",
    "CORTE_RUIM",
    "OUTRO",
)
CATEGORY_LABELS = {
    "BOM_RALLY": "Bom rally",
    "PONTO_RELEVANTE": "Ponto relevante",
    "SEM_ACAO": "Sem ação",
    "PLACAR_ERRADO": "Placar lido errado",
    "CORTE_RUIM": "Corte ruim",
    "OUTRO": "Outro",
}

FEATURE_NAMES = (
    "baseline_score",
    "ocr_confidence",
    "visual_available",
    "visual_continuity",
    "visual_strength",
    "activity_duration",
    "visual_scene_transition",
    "audio_available",
    "audio_coverage",
    "audio_peak",
    "context_tie",
    "context_lead_change",
    "context_streak",
    "activity_truncated",
)

FEATURE_LABELS = {
    "baseline_score": "pontuação base",
    "ocr_confidence": "confiança do OCR",
    "visual_available": "movimento visual observado",
    "visual_continuity": "continuidade visual",
    "visual_strength": "força do movimento",
    "activity_duration": "duração da atividade",
    "visual_scene_transition": "troca de cena",
    "audio_available": "áudio observado",
    "audio_coverage": "cobertura de áudio",
    "audio_peak": "pico de áudio",
    "context_tie": "empate no placar",
    "context_lead_change": "troca de liderança",
    "context_streak": "sequência de pontos",
    "activity_truncated": "janela de atividade truncada",
}


def number(value, default=0.0):
    return float(value) if type(value) in (int, float) and math.isfinite(value) else default


def bounded(value, low=0.0, high=1.0):
    return min(high, max(low, number(value)))


def _dict(value):
    return value if isinstance(value, dict) else {}


def _score(value):
    return int(round(bounded(value, 0.0, 100.0)))


def _confidence(value):
    source = _dict(value)
    return {
        key: None if source.get(key) is None else bounded(source[key])
        for key in ("ocr", "visual", "audio")
    }


def _optional_number(value):
    return number(value) if type(value) in (int, float) and math.isfinite(value) else None


def _signals(value):
    source = _dict(value)
    visual, audio, context = (
        _dict(source.get(key)) for key in ("visual", "audio", "score_context")
    )
    return {
        "version": str(source.get("version", "activity-1"))[:40],
        "visual": {
            "available": visual.get("available") is True,
            "start_pts": _optional_number(visual.get("start_pts")),
            "duration_seconds": bounded(visual.get("duration_seconds"), 0.0, 3600.0),
            "continuity": bounded(visual.get("continuity")),
            "strength": bounded(visual.get("strength")),
            "scene_transition": visual.get("scene_transition") is True,
            "possible_prolonged_activity": visual.get("possible_prolonged_activity") is True,
        },
        "audio": {
            "available": audio.get("available") is True,
            "coverage": bounded(audio.get("coverage")),
            "relative_peak": bounded(audio.get("relative_peak"), 0.0, 20.0),
            "peak_seconds": bounded(audio.get("peak_seconds"), 0.0, 10.0),
        },
        "score_context": {
            "tie": context.get("tie") is True,
            "lead_change": context.get("lead_change") is True,
            "streak": int(bounded(context.get("streak"), 0.0, 100.0)),
            "gap_change": bounded(context.get("gap_change"), 0.0, 100.0),
        },
    }


def snapshot(
    *,
    score,
    confidence=None,
    signals=None,
    activity_start=None,
    activity_duration=None,
    activity_truncated=False,
    reasons=None,
    previous=None,
    current=None,
    classifier_version="highlights-1",
):
    raw = _dict(signals)
    normalized = _signals(raw)
    version = (
        FEATURE_VERSION
        if any(key in raw for key in ("visual", "audio", "score_context"))
        else LEGACY_FEATURE_VERSION
    )
    duration = activity_duration
    if duration is None:
        duration = normalized["visual"]["duration_seconds"]
    return {
        "original_score": _score(score),
        "confidence": _confidence(confidence),
        "signals": normalized,
        "activity_start": _optional_number(activity_start),
        "activity_duration": bounded(duration, 0.0, 3600.0),
        "activity_truncated": activity_truncated is True,
        "reasons": [str(value)[:300] for value in (reasons or [])][:20]
        if isinstance(reasons, (list, tuple))
        else [],
        "previous": [int(value) for value in previous if type(value) is int][:2]
        if isinstance(previous, (list, tuple))
        else [],
        "current": [int(value) for value in current if type(value) is int][:2]
        if isinstance(current, (list, tuple))
        else [],
        "classifier_version": str(classifier_version or "highlights-1")[:80],
        "feature_version": version,
    }


def snapshot_from_metadata(metadata):
    """Build a snapshot from stored clip metadata (VOD or LIVE automation)."""
    value = _dict(metadata)
    signals = _dict(value.get("signals"))
    visual = _dict(signals.get("visual"))
    return snapshot(
        score=value.get("original_score", value.get("score", 0)),
        confidence=value.get("signal_confidence", value.get("confidence")),
        signals=signals,
        activity_start=value.get("activity_start"),
        activity_duration=value.get("activity_duration", visual.get("duration_seconds")),
        activity_truncated=value.get("activity_truncated") is True,
        reasons=value.get("reasons"),
        previous=value.get("previous"),
        current=value.get("current"),
        classifier_version=value.get("assessment_version", "highlights-1"),
    )


def snapshot_from_event(event, assessment, *, activity_truncated=False, classifier_version=None):
    signals = _dict(event.evidence.get("highlights"))
    visual = _dict(signals.get("visual"))
    return snapshot(
        score=assessment.score,
        confidence=assessment.confidence,
        signals=signals,
        activity_start=assessment.activity_start,
        activity_duration=visual.get("duration_seconds"),
        activity_truncated=activity_truncated,
        reasons=assessment.reasons,
        previous=event.evidence.get("previous"),
        current=event.evidence.get("current"),
        classifier_version=classifier_version or "highlights-1",
    )


def extract_features(value):
    """Return the fixed-dimension vector consumed by the local reranker."""
    snapshot_value = _dict(value)
    confidence = _dict(snapshot_value.get("confidence"))
    signals = _dict(snapshot_value.get("signals"))
    visual = _dict(signals.get("visual"))
    audio = _dict(signals.get("audio"))
    context = _dict(signals.get("score_context"))
    duration = bounded(snapshot_value.get("activity_duration"), 0.0, 60.0)
    return {
        "baseline_score": bounded(snapshot_value.get("original_score"), 0.0, 100.0) / 100.0,
        "ocr_confidence": bounded(confidence.get("ocr")),
        "visual_available": 1.0 if visual.get("available") is True else 0.0,
        "visual_continuity": bounded(visual.get("continuity")),
        "visual_strength": bounded(visual.get("strength")),
        "activity_duration": duration / 60.0,
        "visual_scene_transition": 1.0 if visual.get("scene_transition") is True else 0.0,
        "audio_available": 1.0 if audio.get("available") is True else 0.0,
        "audio_coverage": bounded(audio.get("coverage")),
        "audio_peak": bounded(audio.get("relative_peak"), 0.0, 5.0) / 5.0,
        "context_tie": 1.0 if context.get("tie") is True else 0.0,
        "context_lead_change": 1.0 if context.get("lead_change") is True else 0.0,
        "context_streak": bounded(context.get("streak"), 0.0, 5.0) / 5.0,
        "activity_truncated": 1.0 if snapshot_value.get("activity_truncated") is True else 0.0,
    }
