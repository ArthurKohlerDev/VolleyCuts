"""Deterministic, explainable reliability scoring; no sports semantics are inferred."""

import hashlib
import math
from dataclasses import dataclass

from volleycuts.vision.models import VisualEvent


@dataclass(frozen=True)
class ScoreSignal:
    id: str
    context: tuple[str, ...]
    pts: float
    previous: tuple[int, int]
    current: tuple[int, int]
    confirmed: bool
    confidence: float | None = None
    stable_before: float | None = None
    stable_after: float | None = None
    warning: bool = False

    def __post_init__(self):
        values = (self.pts, self.confidence, self.stable_before, self.stable_after)
        if any(v is not None and (not math.isfinite(v) or v < 0) for v in values):
            raise ValueError("invalid signal timing or confidence")
        if self.confidence is not None and self.confidence > 1:
            raise ValueError("invalid confidence")
        if not self.id or not self.context or any(not v for v in self.context):
            raise ValueError("signal identity required")
        if any(
            len(s) != 2 or any(type(v) is not int or v < 0 for v in s)
            for s in (self.previous, self.current)
        ):
            raise ValueError("invalid score")

    @classmethod
    def from_event(cls, event: VisualEvent) -> "ScoreSignal":
        if event.type != "SCORE_CHANGED" or event.source != "vision.score":
            raise ValueError("only confirmed visual score changes are supported")
        return cls(
            event.id,
            (event.broadcaster_id, event.stream_id, event.epoch, event.timeline_group),
            event.pts,
            tuple(event.evidence["previous"]),
            tuple(event.evidence["current"]),
            True,
            event.confidence,
        )


@dataclass(frozen=True)
class Weights:
    confirmed: int = 30
    plausible: int = 10
    confidence: int = 20
    stable_before: int = 10
    stable_after: int = 10
    warning_penalty: int = 15
    nearby_penalty: int = 10
    reset_penalty: int = 25

    def __post_init__(self):
        if any(type(v) is not int or not 0 <= v <= 100 for v in vars(self).values()):
            raise ValueError("weights must be integers between 0 and 100")


def classification(score: int) -> str:
    if not 0 <= score <= 100:
        raise ValueError("score outside 0..100")
    for threshold, label in (
        (95, "destaque"),
        (80, "excelente"),
        (60, "bom"),
        (40, "regular"),
        (0, "ignorar"),
    ):
        if score >= threshold:
            return label
    raise AssertionError("unreachable")


def score_signal(
    signal: ScoreSignal, *, nearby: bool = False, weights: Weights = Weights()
) -> tuple[int, tuple[str, ...]]:
    delta = tuple(b - a for a, b in zip(signal.previous, signal.current))
    plausible = sorted(delta) == [0, 1]
    reset = signal.current == (0, 0) and signal.previous != (0, 0)
    total, reasons = 0, []
    for condition, value, label in (
        (signal.confirmed, weights.confirmed, "confirmacao_temporal"),
        (plausible, weights.plausible, "incremento_plausivel_sem_semantica_de_ponto"),
        (reset, -weights.reset_penalty, "reset_nao_e_destaque_esportivo"),
        (signal.warning, -weights.warning_penalty, "alerta_de_leitura"),
        (nearby, -weights.nearby_penalty, "evento_proximo_menos_5s"),
    ):
        if condition:
            total += value
            reasons.append(f"{label}:{value:+d}")
    if not plausible and not reset:
        total -= weights.warning_penalty
        reasons.append(f"mudanca_implausivel:{-weights.warning_penalty:+d}")
    for value, weight, label in (
        (signal.confidence, weights.confidence, "confianca_ocr"),
        (signal.stable_before, weights.stable_before, "estabilidade_antes"),
        (signal.stable_after, weights.stable_after, "estabilidade_depois"),
    ):
        if value is None:
            reasons.append(label + ":indisponivel_sem_bonus")
        else:
            contribution = round(weight * min(value if label == "confianca_ocr" else value / 2, 1))
            total += contribution
            reasons.append(f"{label}:{contribution:+d}")
    return max(0, min(100, total)), tuple(reasons)


@dataclass(frozen=True)
class Candidate:
    id: str
    signals: tuple[ScoreSignal, ...]
    score: int
    reasons: tuple[str, ...]
    start: float
    end: float


def clip_window(first: float, last: float, duration: float) -> tuple[float, float]:
    if not all(math.isfinite(v) for v in (first, last, duration)):
        raise ValueError("nonfinite timing")
    if not 0 <= first <= last <= duration or last - first > 25:
        raise ValueError("events outside media or group too wide")
    length = min(30.0, duration)
    start = max(0.0, min(last - 25, duration - length))
    end = start + length
    if not start <= first <= last <= end:
        raise ValueError("event excluded from clip")
    return start, end


def build_candidates(
    signals: list[ScoreSignal], duration: float, weights: Weights = Weights()
) -> tuple[list[Candidate], int]:
    by_id, by_signature, unique = {}, set(), []
    for s in sorted(signals, key=lambda s: (s.context, s.pts, s.id)):
        if s.id in by_id:
            if by_id[s.id] != s:
                raise ValueError("conflicting event identity")
            continue
        by_id[s.id] = s
        signature = (s.context, s.pts, s.previous, s.current)
        if signature in by_signature:
            continue
        by_signature.add(signature)
        unique.append(s)
    groups: list[list[ScoreSignal]] = []
    for s in unique:
        if not s.confirmed:
            continue
        if (
            groups
            and groups[-1][-1].context == s.context
            and s.pts - groups[-1][-1].pts <= 15
            and s.pts - groups[-1][0].pts <= 25
        ):
            groups[-1].append(s)
        else:
            groups.append([s])
    candidates = []
    for group in groups:
        scored = []
        for s in group:
            nearby = any(
                o.id != s.id and o.context == s.context and abs(o.pts - s.pts) < 5 for o in unique
            )
            value, reasons = score_signal(s, nearby=nearby, weights=weights)
            scored.append((value, s.pts, s.id, reasons))
        best = max(scored, key=lambda x: (x[0], -x[1], x[2]))
        # A reliable member must not hide suspect readings elsewhere in the same clip.
        group_warning = any(s.warning for s in group)
        group_nearby = any(
            abs(a.pts - b.pts) < 5 for i, a in enumerate(group) for b in group[i + 1 :]
        )
        value, reasons = best[0], best[3]
        if group_warning and not any(r.startswith("alerta_de_leitura:") for r in reasons):
            value -= weights.warning_penalty
            reasons += (f"alerta_em_outro_evento_do_grupo:{-weights.warning_penalty:+d}",)
        if group_nearby and not any(r.startswith("evento_proximo_menos_5s:") for r in reasons):
            value -= weights.nearby_penalty
            reasons += (f"eventos_proximos_no_grupo:{-weights.nearby_penalty:+d}",)
        start, end = clip_window(group[0].pts, group[-1].pts, duration)
        identifier = hashlib.sha256(repr(tuple(s.id for s in group)).encode()).hexdigest()[:20]
        candidates.append(
            Candidate(
                identifier,
                tuple(group),
                max(0, value),
                reasons + (f"eventos_agrupados:{len(group)}_sem_bonus",),
                start,
                end,
            )
        )
    return candidates, len(signals) - len(unique)


def select_candidates(
    candidates: list[Candidate], *, limit: int = 10, experimental: bool = False, threshold: int = 60
) -> list[Candidate]:
    if not 1 <= limit <= 10 or not 0 <= threshold <= 100:
        raise ValueError("invalid selection limits")
    selected = []
    for c in sorted(candidates, key=lambda c: (-c.score, c.start, c.id)):
        if c.score < threshold and not experimental:
            continue
        # Offline input is one VOD: even context changes must not duplicate the same media.
        if any(max(c.start, o.start) < min(c.end, o.end) for o in selected):
            continue
        selected.append(c)
        if len(selected) == limit:
            break
    return selected
