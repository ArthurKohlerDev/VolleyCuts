"""Offline one-to-one evaluation against authorized, human annotated intervals."""

import math


def evaluate(annotations: list[dict], predictions: list[dict]) -> dict:
    for row in [*annotations, *predictions]:
        if (
            not isinstance(row.get("session"), str)
            or not row["session"]
            or any(
                type(row.get(k)) not in (int, float) or not math.isfinite(row[k])
                for k in ("start", "end")
            )
            or not 0 <= row["start"] < row["end"]
        ):
            raise ValueError("invalid annotated or predicted interval")
    matched, duplicates, false_positive = set(), 0, 0
    for prediction in sorted(predictions, key=lambda r: -r.get("score", 0)):
        overlaps = []
        for index, annotation in enumerate(annotations):
            if annotation["session"] != prediction["session"]:
                continue
            intersection = max(
                0.0,
                min(annotation["end"], prediction["end"])
                - max(annotation["start"], prediction["start"]),
            )
            union = max(annotation["end"], prediction["end"]) - min(
                annotation["start"], prediction["start"]
            )
            if intersection / union >= 0.5:
                overlaps.append(index)
        available = [index for index in overlaps if index not in matched]
        if available:
            matched.add(available[0])
        else:
            false_positive += 1
            duplicates += bool(overlaps)
    reviewed = [p for p in predictions if p.get("review") in {"APPROVED", "REJECTED"}]
    latencies = [
        p["latency_seconds"]
        for p in predictions
        if type(p.get("latency_seconds")) in (float, int)
        and math.isfinite(p["latency_seconds"])
        and p["latency_seconds"] >= 0
    ]
    return {
        "annotations": len(annotations),
        "predictions": len(predictions),
        "matched": len(matched),
        "false_positives": false_positive,
        "missed": len(annotations) - len(matched),
        "duplicates": duplicates,
        "recall": len(matched) / len(annotations) if annotations else None,
        "temporal_precision": len(matched) / len(predictions) if predictions else None,
        "reviewed": len(reviewed),
        "approval": sum(p["review"] == "APPROVED" for p in reviewed) / len(reviewed)
        if reviewed
        else None,
        "mean_latency_seconds": sum(latencies) / len(latencies) if latencies else None,
        "latency_samples": len(latencies),
    }
