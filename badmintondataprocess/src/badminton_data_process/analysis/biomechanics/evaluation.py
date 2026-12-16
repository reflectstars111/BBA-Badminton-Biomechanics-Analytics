from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, Mapping

from badminton_data_process.core.io import read_csv_rows, write_json


GROUND_TRUTH_FIELDS = [
    "video_stem",
    "rally_id",
    "event_id",
    "reference_frame",
    "player_id",
    "stroke_class",
    "annotation_scope",
    "review_status",
    "review_image",
    "notes",
]


def _frame(row: Mapping[str, object], field: str) -> int | None:
    try:
        return int(float(str(row.get(field, ""))))
    except (TypeError, ValueError):
        return None


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _top2_classes(row: Mapping[str, object]) -> set[str]:
    try:
        payload = json.loads(str(row.get("top2_json") or "[]"))
    except (TypeError, json.JSONDecodeError):
        return set()
    return {
        str(item.get("stroke_class", ""))
        for item in payload
        if isinstance(item, dict) and item.get("stroke_class")
    }


def _align(refs, preds, tolerance):
    """Monotone one-to-one assignment. Maximize hits, then minimize timing error."""
    n, m = len(refs), len(preds)
    trace = [bytearray(m+1) for _ in range(n+1)]
    prev = [(0, 0)] * (m+1)
    for i, a in enumerate(refs, 1):
        row = [(0, 0)]
        for j, b in enumerate(preds, 1):
            score = max(prev[j], row[-1])
            trace[i][j] = 1 if prev[j] == score else 2
            error = abs(a[0] - b[0])
            pair = prev[j-1][0]+1, prev[j-1][1]-error
            if error <= tolerance and pair > score:
                score, trace[i][j] = pair, 3
            row.append(score)
        prev = row
    pairs = {}
    while n and m:
        direction = trace[n][m]
        if direction == 3:
            pairs[n-1] = m-1
        n -= direction != 2
        m -= direction != 1
    return pairs


def _evaluate_sequences(references, predictions, tolerance, exhaustive):
    def group(rows, field):
        grouped = defaultdict(list)
        for row in rows:
            frame = _frame(row, field)
            if frame is None or frame < 0:
                raise ValueError(f"Invalid {field}")
            grouped[str(row.get("video_stem", "")), str(row.get("rally_id", ""))].append((frame, row))
        for values in grouped.values():
            values.sort(key=lambda pair: pair[0])
        return grouped

    truth = group(references, "reference_frame")
    guesses = group(predictions, "candidate_frame")
    matches = []
    totals = {3: 0, 5: 0}
    correct = Counter()
    for key, refs in truth.items():
        preds = guesses.get(key, [])
        mapping = _align(refs, preds, tolerance)
        for i, j in sorted(mapping.items()):
            matches.append((preds[j][1], refs[i][1], abs(preds[j][0] - refs[i][0])))
        if not exhaustive:
            continue
        for size in totals:
            for start in range(len(refs)-size+1):
                idx = range(start, start+size)
                totals[size] += 1
                first = mapping.get(start)
                if first is None or any(mapping.get(i) != first+i-start for i in idx):
                    continue
                for i in idx:
                    p, r = preds[mapping[i]][1], refs[i][1]
                    if (not r.get("stroke_class") or r.get("player_id") not in {"near", "far"}
                            or p.get("event_eligibility", "eligible") != "eligible"
                            or p.get("classification_eligibility", "eligible") != "eligible"
                            or p.get("stroke_class") != r["stroke_class"]
                            or p.get("player_id") != r["player_id"]):
                        break
                else:
                    correct[size] += 1
    windows = {str(n): dict(correct=correct[n], total=count, rate=_ratio(correct[n], count))
               for n, count in totals.items()} if exhaustive else None
    return matches, windows


def evaluate_action_events(
    predicted_rows: Iterable[Mapping[str, object]],
    ground_truth_rows: Iterable[Mapping[str, object]],
    *,
    tolerance_frames: int = 3,
) -> dict[str, object]:
    if tolerance_frames < 0:
        raise ValueError("tolerance_frames must be non-negative")
    all_predictions = [dict(row) for row in predicted_rows]
    truth_rows = [dict(row) for row in ground_truth_rows]
    if any(r.get("split") == "holdout" for r in truth_rows):
        from .bst import STROKE_GROUP_LABELS

        # The blind sheet labels the tactical groups, not BST fine-grained variants.
        for row in all_predictions:
            name = row.get("stroke_class")
            group = STROKE_GROUP_LABELS.get(name, ("",))[0]
            row["stroke_class"] = {"高远球": "clear", "吊球": "slice", "杀球": "smash", "挑球": "lift",
                                   "网前小球": "net_drop", "平抽": "drive", "发球": "serve"}.get(group, name)
            if row.get("classification_eligibility", "eligible") != "eligible":
                row["stroke_class"] = ""
    reviewed_rows = [
        row
        for row in truth_rows
        if str(row.get("review_status", "accepted")).lower()
        in {"accepted", "rejected"}
    ]
    references = [
        row
        for row in reviewed_rows
        if str(row.get("review_status", "accepted")).lower() == "accepted"
    ]
    scopes = {
        str(row.get("annotation_scope") or "exhaustive").strip().lower()
        for row in reviewed_rows
    }
    annotation_scope = scopes.pop() if len(scopes) == 1 else (
        "mixed" if scopes else "unreviewed"
    )

    # A prediction-seeded review sheet only evaluates rows the reviewer has
    # accepted or rejected. Pending rows are deliberately excluded instead of
    # becoming false positives. An exhaustive sheet covers complete rally
    # groups and can therefore support recall.
    def event_identity(row):
        return str(row.get("video_stem")), str(row.get("rally_id")), str(row.get("event_id"))

    reviewed_event_ids = {event_identity(row) for row in reviewed_rows if row.get("event_id")}
    reviewed_groups = {
        (str(row.get("video_stem", "")), str(row.get("rally_id", "")))
        for row in reviewed_rows
    }
    if annotation_scope == "prediction_seeded":
        predictions = [
            row
            for row in all_predictions
            if event_identity(row) in reviewed_event_ids
        ]
    elif reviewed_groups:
        predictions = [
            row
            for row in all_predictions
            if (str(row.get("video_stem", "")), str(row.get("rally_id", "")))
            in reviewed_groups
        ]
    else:
        predictions = []
    complete = annotation_scope == "exhaustive" and len(reviewed_rows) == len(truth_rows)
    matches, windows = _evaluate_sequences(references, predictions, tolerance_frames, complete)

    true_positive = len(matches)
    false_positive = len(predictions) - true_positive
    false_negative = len(references) - true_positive
    player_correct = sum(
        prediction.get("player_id") == reference.get("player_id")
        for prediction, reference, _ in matches
    )
    class_pairs = [
        (str(prediction.get("stroke_class") or "unknown"), str(reference.get("stroke_class")))
        for prediction, reference, _ in matches
        if reference.get("stroke_class")
    ]
    top1_correct = sum(predicted == expected for predicted, expected in class_pairs)
    top2_correct = sum(
        str(reference.get("stroke_class")) in _top2_classes(prediction)
        for prediction, reference, _ in matches
        if reference.get("stroke_class")
    )
    classes = sorted({expected for _, expected in class_pairs})
    f1_values = []
    per_class = {}
    for class_name in classes:
        tp = sum(predicted == expected == class_name for predicted, expected in class_pairs)
        fp = sum(predicted == class_name and expected != class_name for predicted, expected in class_pairs)
        fn = sum(predicted != class_name and expected == class_name for predicted, expected in class_pairs)
        precision = _ratio(tp, tp + fp) or 0.0
        recall = _ratio(tp, tp + fn) or 0.0
        f1_values.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
        per_class[class_name] = dict(f1=f1_values[-1], recall=recall, support=tp+fn)
    reject_reasons = Counter(
        str(row.get("classification_reject_reason"))
        for row in predictions
        if row.get("classification_eligibility") != "eligible"
        and row.get("classification_reject_reason")
    )
    errors = [error for _, _, error in matches]
    return {
        "schema_version": "bba_biomechanics_evaluation_v2",
        "tolerance_frames": tolerance_frames,
        "annotation_scope": annotation_scope,
        "reviewed_rows": len(reviewed_rows),
        "pending_rows": sum(
            str(row.get("review_status", "")).lower() == "pending"
            for row in truth_rows
        ),
        "ground_truth_events": len(references),
        "predicted_events": len(all_predictions),
        "evaluated_predictions": len(predictions),
        "matched_events": true_positive,
        "false_positive_events": false_positive,
        "false_negative_events": (
            false_negative if complete else None
        ),
        "precision": _ratio(true_positive, true_positive + false_positive),
        "recall": (
            _ratio(true_positive, true_positive + false_negative)
            if complete
            else None
        ),
        "mean_absolute_frame_error": statistics.fmean(errors) if errors else None,
        "median_absolute_frame_error": statistics.median(errors) if errors else None,
        "player_attribution_accuracy": _ratio(player_correct, true_positive),
        "classification_samples": len(class_pairs),
        "continuous_strokes": windows,
        "per_class": per_class,
        "macro_recall": statistics.fmean(c["recall"] for c in per_class.values()) if per_class else None,
        "classification_top1_accuracy": _ratio(top1_correct, len(class_pairs)),
        "classification_top2_accuracy": _ratio(top2_correct, len(class_pairs)),
        "classification_macro_f1": statistics.fmean(f1_values) if f1_values else None,
        "classification_reject_ratio": _ratio(
            sum(row.get("classification_eligibility") != "eligible" for row in predictions),
            len(predictions),
        ),
        "classification_reject_reasons": dict(sorted(reject_reasons.items())),
    }


def evaluate_action_event_csv(
    predictions_csv: Path,
    ground_truth_csv: Path,
    output_json: Path,
    *,
    tolerance_frames: int = 3,
) -> dict[str, object]:
    result = evaluate_action_events(
        read_csv_rows(predictions_csv),
        list(_read_truth(ground_truth_csv)),
        tolerance_frames=tolerance_frames,
    )
    write_json(output_json, result)
    return result


def _read_truth(path):
    import csv

    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate BBA biomechanics action events.")
    parser.add_argument("predictions", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tolerance-frames", type=int, default=3)
    args = parser.parse_args(argv)
    if args.tolerance_frames < 0:
        parser.error("--tolerance-frames must be non-negative")
    result = evaluate_action_event_csv(
        args.predictions,
        args.ground_truth,
        args.output,
        tolerance_frames=args.tolerance_frames,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
