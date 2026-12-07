"""Small, deterministic logistic reranker trained only from VOD reviews.

The model never replaces the OCR/score-change contract. It only adds a bounded
adjustment (-20..+20) to the baseline ``highlights-1`` score before the existing
global ranking (threshold, overlap removal and limits) runs.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone

from volleycuts.learning.features import (
    ADJUSTMENT_SCALE,
    FEATURE_LABELS,
    FEATURE_NAMES,
    extract_features,
)

MODEL_KIND = "adaptive"
MODEL_FAMILY = "adaptive-1"


class ModelError(Exception):
    def __init__(self, category, message=""):
        super().__init__(category)
        self.category = category
        self.message = message or category


def _sigmoid(value):
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    factor = math.exp(value)
    return factor / (1.0 + factor)


def _vector(snapshot):
    values = extract_features(snapshot)
    return [float(values[name]) for name in FEATURE_NAMES]


def _snapshot(example):
    return {
        "original_score": example.get("original_score") or 0,
        "confidence": example.get("confidence") or {},
        "signals": example.get("signals") or {},
        "activity_start": example.get("activity_start"),
        "activity_duration": example.get("activity_duration"),
        "activity_truncated": example.get("activity_truncated") is True,
    }


def _fit(rows, *, epochs=500, learning_rate=0.5, regularization=0.05):
    """Full-batch gradient descent on balanced examples."""
    count = len(rows)
    positive = sum(1 for row in rows if row["label"] == 1)
    negative = count - positive
    if not count or not positive or not negative:
        raise ModelError("training_requires_both_classes")
    weights = [0.0] * len(FEATURE_NAMES)
    bias = math.log(positive / negative)
    for _ in range(epochs):
        gradient = [regularization * value for value in weights]
        gradient_bias = 0.0
        for row in rows:
            value = bias + sum(w * x for w, x in zip(weights, row["vector"]))
            probability = _sigmoid(value)
            error = (probability - row["label"]) * row["weight"]
            for index, feature in enumerate(row["vector"]):
                gradient[index] += error * feature
            gradient_bias += error
        weights = [
            weight - learning_rate * gradient[index] / count
            for index, weight in enumerate(weights)
        ]
        bias -= learning_rate * gradient_bias / count
    return {
        "kind": MODEL_KIND,
        "family": MODEL_FAMILY,
        "feature_names": list(FEATURE_NAMES),
        "weights": [round(value, 6) for value in weights],
        "bias": round(bias, 6),
        "scale": ADJUSTMENT_SCALE,
        "regularization": regularization,
        "epochs": epochs,
    }


def _prepared(example):
    return {
        "clip_id": example.get("clip_id") or "",
        "vod_id": example.get("vod_id"),
        "label": 1 if example.get("decision") == "APPROVED" else 0,
        "vector": _vector(_snapshot(example)),
        "snapshot": _snapshot(example),
    }


def _weight(row, positive, negative, count):
    return count / (2.0 * positive) if row["label"] else count / (2.0 * negative)


def _score(snapshot, params):
    vector = _vector(snapshot)
    weights = params.get("weights") or []
    if len(weights) != len(vector):
        raise ModelError("invalid_model")
    value = float(params.get("bias", 0.0)) + sum(
        float(weight) * feature for weight, feature in zip(weights, vector)
    )
    probability = _sigmoid(value)
    scale = float(params.get("scale", ADJUSTMENT_SCALE))
    adjustment = int(round(scale * (2.0 * probability - 1.0)))
    adjustment = max(-int(scale), min(int(scale), adjustment))
    original = max(0, min(100, int(round(float(snapshot.get("original_score") or 0)))))
    return original, adjustment, probability


def _reasons(snapshot, params, adjustment, probability):
    vector = _vector(snapshot)
    contributions = [
        (name, float(weight) * feature)
        for name, weight, feature in zip(
            FEATURE_NAMES, params.get("weights") or [], vector
        )
    ]
    selected = sorted(
        (item for item in contributions if abs(item[1]) >= 0.01),
        key=lambda item: (-abs(item[1]), item[0]),
    )[:3]
    detail = ", ".join(
        f"{FEATURE_LABELS.get(name, name)} {'+' if value >= 0 else ''}{value:.2f}"
        for name, value in selected
    )
    reason = (
        f"Modelo adaptativo: {adjustment:+d} ponto(s); probabilidade estimada "
        f"{probability * 100:.0f}%."
    )
    if detail:
        reason += f" Sinais: {detail}."
    return [reason]


def adjust(snapshot, params):
    original, adjustment, probability = _score(snapshot, params)
    return {
        "original_score": original,
        "adjustment": adjustment,
        "score": max(0, min(100, original + adjustment)),
        "probability": round(probability, 6),
        "reasons": _reasons(snapshot, params, adjustment, probability),
    }


def apply_to_candidate(candidate, params):
    """Mutate a VOD candidate while retaining all baseline evidence."""
    snapshot = {
        "original_score": candidate.get("original_score", candidate.get("score", 0)),
        "confidence": candidate.get("confidence") or {},
        "signals": candidate.get("signals") or {},
        "activity_start": candidate.get("activity_start"),
        "activity_duration": candidate.get("activity_duration"),
        "activity_truncated": candidate.get("activity_truncated") is True,
    }
    result = adjust(snapshot, params)
    candidate["original_score"] = result["original_score"]
    candidate["baseline_score"] = result["original_score"]
    candidate["adjustment"] = result["adjustment"]
    candidate["score"] = result["score"]
    candidate["model_probability"] = result["probability"]
    candidate["model_reasons"] = result["reasons"]
    candidate["model_version"] = params.get("version") or params.get("family", MODEL_FAMILY)
    return candidate


def _precision_at(rows, key, k):
    if not rows:
        return None
    ordered = sorted(rows, key=lambda row: (-row[key], row["clip_id"]))
    top = ordered[: min(k, len(ordered))]
    return round(sum(row["label"] for row in top) / len(top), 4)


def _accuracy(rows, key, threshold):
    if not rows:
        return None
    return round(sum((row[key] >= threshold) == bool(row["label"]) for row in rows) / len(rows), 4)


def _evaluate(rows):
    baseline = {
        "precision_at_10": _precision_at(rows, "baseline_score", 10),
        "precision_at_20": _precision_at(rows, "baseline_score", 20),
        "accuracy": _accuracy(rows, "baseline_score", 60),
    }
    adaptive = {
        "precision_at_10": _precision_at(rows, "adaptive_score", 10),
        "precision_at_20": _precision_at(rows, "adaptive_score", 20),
        "accuracy": _accuracy(rows, "adaptive_score", 60),
    }
    return {"baseline": baseline, "adaptive": adaptive}


def _delta(baseline, adaptive):
    return {
        key: round((adaptive.get(key) or 0) - (baseline.get(key) or 0), 4)
        for key in ("precision_at_10", "precision_at_20", "accuracy")
    }


def train_model(examples, *, created_at=None):
    """Train and validate with leave-one-VOD-out, then refit on all examples."""
    rows = [_prepared(example) for example in examples]
    positives = sum(row["label"] for row in rows)
    negatives = len(rows) - positives
    vods = sorted({row["vod_id"] for row in rows if row["vod_id"]})
    if not rows or not positives or not negatives or len(vods) < 3:
        raise ModelError("insufficient_examples")
    count = len(rows)
    weighted = [
        {**row, "weight": _weight(row, positives, negatives, count)} for row in rows
    ]
    if len(vods) >= 3:
        evaluated = []
        folds = []
        for vod in vods:
            train = [row for row in weighted if row["vod_id"] != vod]
            test = [row for row in weighted if row["vod_id"] == vod]
            if not train or not test:
                continue
            if not {row["label"] for row in train} == {0, 1}:
                folds.append({"vod_id": vod, "state": "skipped", "reason": "single_class_train"})
                continue
            params = _fit(train)
            for row in test:
                original, adjustment, probability = _score(row["snapshot"], params)
                evaluated.append(
                    {
                        **row,
                        "baseline_score": original,
                        "adaptive_score": max(0, min(100, original + adjustment)),
                        "probability": probability,
                    }
                )
            folds.append({"vod_id": vod, "state": "evaluated", "examples": len(test)})
        metrics = _evaluate(evaluated)
        split = "leave_one_vod_out"
        labelled = {row["label"] for row in evaluated}
    else:
        evaluated = []
        folds = []
        metrics = {"baseline": {}, "adaptive": {}}
        split = "in_sample"
        labelled = set()
    metrics.update(
        {
            "samples": len(rows),
            "approved": positives,
            "rejected": negatives,
            "vods": len(vods),
            "tested_samples": len(evaluated),
            "split": split,
            "folds": folds,
            "delta": _delta(metrics["baseline"], metrics["adaptive"]),
        }
    )
    measures = (
        metrics["baseline"].get("precision_at_10"),
        metrics["baseline"].get("precision_at_20"),
        metrics["adaptive"].get("precision_at_10"),
        metrics["adaptive"].get("precision_at_20"),
    )
    if (
        split != "leave_one_vod_out"
        or len(evaluated) < 8
        or len(labelled) < 2
        or any(value is None for value in measures)
    ):
        metrics["recommendation"] = "INCONCLUSIVE"
        metrics["note"] = (
            "Amostra pequena ou validação incompleta por VOD; o modelo não deve ser "
            "ativado sem revisão humana."
        )
    elif (
        metrics["delta"]["precision_at_10"] >= 0
        and metrics["delta"]["precision_at_20"] >= 0
        and metrics["delta"]["accuracy"] >= 0
    ):
        metrics["recommendation"] = "READY"
        metrics["note"] = (
            "Validação leave-one-VOD-out não inferior ao baseline; o modelo final foi "
            "reajustado com todos os exemplos e pode ser comparado na próxima VOD."
        )
    else:
        metrics["recommendation"] = "NOT_RECOMMENDED"
        metrics["note"] = (
            "O modelo ficou inferior ao baseline em ao menos uma medida; a ativação "
            "permanece bloqueada."
        )
    params = _fit(weighted)
    payload = json.dumps(
        [
            [row["clip_id"], row["label"], row["vod_id"]]
            for row in sorted(rows, key=lambda row: (row["clip_id"], row["label"]))
        ],
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode()).hexdigest()[:10]
    now = created_at or datetime.now(timezone.utc)
    if isinstance(now, str):
        timestamp = now
    else:
        timestamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    version = f"{MODEL_FAMILY}-{digest}"
    params["version"] = version
    model_id = f"{version}-{timestamp}"
    return {
        "model_id": model_id,
        "kind": MODEL_KIND,
        "version": version,
        "params": params,
        "metrics": metrics,
        "created_at": now if isinstance(now, str) else now.isoformat(),
        "notes": metrics["note"],
    }
