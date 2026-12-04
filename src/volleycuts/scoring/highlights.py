"""Experimental highlight relevance, independent from OCR reliability."""

from dataclasses import dataclass
import math

from volleycuts.vision.models import VisualEvent

VERSION = "highlights-1"


@dataclass(frozen=True)
class Assessment:
    score: int
    confidence: dict
    reasons: tuple[str, ...]
    activity_start: float | None


def number(value, default=0.0):
    return float(value) if type(value) in (int, float) and math.isfinite(value) else default


def assess(event: VisualEvent) -> Assessment:
    previous, current = event.evidence.get("previous", []), event.evidence.get("current", [])
    valid = (
        event.type == "SCORE_CHANGED"
        and event.source == "vision.score"
        and len(previous) == len(current) == 2
        and all(type(v) is int and v >= 0 for v in [*previous, *current])
        and sorted(b - a for a, b in zip(previous, current)) == [0, 1]
        and event.confidence >= 0.7
    )
    confidence = {"ocr": event.confidence, "visual": None, "audio": None}
    if not valid:
        return Assessment(
            0,
            confidence,
            ("Mudança de placar sem incremento unitário confiável; não selecionada.",),
            None,
        )
    signals = event.evidence.get("highlights", {})
    if not isinstance(signals, dict):
        signals = {}
    visual, audio, context = (signals.get(k, {}) for k in ("visual", "audio", "score_context"))
    visual, audio, context = (
        value if isinstance(value, dict) else {} for value in (visual, audio, context)
    )
    reasons, score, start = ["Mudança de placar confirmada (+15)."], 15, None
    moving = (
        visual.get("available") is True
        and not visual.get("scene_transition")
        and number(visual.get("duration_seconds")) >= 2
        and number(visual.get("continuity")) >= 0.65
    )
    if moving:
        confidence["visual"] = min(1.0, max(0.0, number(visual.get("continuity"))))
        strength = min(1.0, max(0.0, number(visual.get("strength"))))
        points = round(15 + 10 * strength)
        score += points
        reasons.append(f"Movimento contínuo na área de jogo (+{points}).")
        duration = min(60.0, number(visual.get("duration_seconds")))
        if duration >= 8:
            score += 20
            reasons.append("Atividade visual prolongada; possível rally, ainda não validado (+20).")
        if number(visual.get("continuity")) >= 0.85:
            score += 5
            reasons.append("Continuidade visual elevada (+5).")
        proposed = number(visual.get("start_pts"), -1)
        if event.pts - 60 <= proposed <= event.pts:
            start = proposed
        if audio.get("available") is True:
            confidence["audio"] = min(1.0, max(0.0, number(audio.get("coverage"))))
            if (
                number(audio.get("relative_peak")) >= 2.5
                and 0.2 <= number(audio.get("peak_seconds")) <= 1.5
            ):
                score += 10
                reasons.append(
                    "Energia de áudio acima do padrão perto do evento (+10); significado não identificado."
                )
    else:
        reasons.append(
            "Evidência visual insuficiente de destaque; áudio/contexto não substituem atividade."
        )
    if not audio.get("available"):
        reasons.append("Áudio ausente, desativado ou sem baseline; sem bônus.")
    context_points = 0
    for condition, points, reason in (
        (context.get("tie") is True, 5, "Empate observado"),
        (context.get("lead_change") is True, 8, "Troca de liderança observada"),
        (number(context.get("streak")) >= 3, 3, "Sequência de incrementos observada"),
    ):
        if condition:
            context_points += points
            reasons.append(f"{reason} (+{points}).")
    score += min(15, context_points)
    return Assessment(min(100, score), confidence, tuple(reasons), start)


def position(
    event_pts: float, activity_start: float | None, duration: float
) -> tuple[float, float, bool]:
    """Fixed configured length; move context forward only when it fits and is observed."""
    after = min(5.0, duration / 6)
    before = duration - after
    truncated = False
    if activity_start is not None:
        required = max(0.0, event_pts - activity_start + 0.5)
        before = max(before, min(duration - 0.5, required))
        after = duration - before
        truncated = required > before
    return before, after, truncated
