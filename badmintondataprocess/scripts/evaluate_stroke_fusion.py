"""Train a research model on Fine-Badminton and export offline review diagnostics."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from badminton_data_process.analysis.biomechanics import stroke_fusion as fusion
from badminton_data_process.analysis.biomechanics import stroke_training as flight
from badminton_data_process.core.io import read_csv_rows, write_json


def train_public(paths, estimator):
    rows = []
    diagnostics = []
    usable = []
    seen = set()
    counts = Counter()
    for path in paths:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                sample = json.loads(line)
                match, start = str(sample["match"]), sample["start"]
                if (match, start) in seen:
                    raise ValueError(f"Duplicate action in match {match} at {start}")
                seen.add((match, start))
                counts[match] += 1
                diagnostic = {k: sample[k] for k in ("match", "start", "end", "player_id", "label")}
                diagnostics.append(diagnostic)
                if "event" not in sample:
                    continue
                # Each overlapping window has its own estimates. The holdout unit is the whole match.
                common = dict(video_stem=match, rally_id=str(sample["rally"]), player_id=sample["player_id"])
                event = dict(common, **sample["event"])
                index = fusion.FusionIndex([dict(common, **p) for p in sample["players"]],
                                           [dict(common, **p) for p in sample["shuttles"]], [event])
                values = index.extract(event, event["candidate_frame"])
                if values is not None:
                    diagnostic.update(frame=event["candidate_frame"],
                                      racket_source=event.get("racket_source") if values[-1] is not None else "")
                    usable.append(diagnostic)
                    rows.append((match, sample["label"], values))
    if len({r[0] for r in rows}) < 2:
        raise ValueError("Need usable observations from at least two separate matches")
    def record(index, block, prediction, score):
        usable[index][block] = prediction
        usable[index][block + "_score"] = score

    model = fusion.fit_rows(rows, source="fine_badminton_research", on_prediction=record, estimator=estimator,
                            skipped={"insufficient_observations": len(seen) - len(rows)},
                            split="leave_one_match_out")
    model.update(intervals_by_match=counts, dataset="https://zenodo.org/records/20292976",
                 attribution="Tianyu Wang, Junjie Wu, Jingquan Gao, Shishuo Li (2026), CC BY-NC 4.0")
    return model, diagnostics


def export(model, contacts, out):
    events = read_csv_rows(contacts / "events.csv")
    index = fusion.FusionIndex(read_csv_rows(contacts / "players.csv"),
                               read_csv_rows(contacts / "shuttles.csv"), events)
    fields = ["video_stem", "rally_id", "event_id", "candidate_frame", "player_id",
              "flight", "pose", "racket", "research_label", "model_score"]
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for event in events:
            row = {key: event[key] for key in fields[:5]}
            values = index.extract(event, int(event["candidate_frame"]))
            row.update(flight=int(bool(values and values[0] is not None)),
                       pose=int(bool(values and values[len(flight.FEATURES)] is not None)),
                       racket=int(bool(values and values[-1] is not None)))
            if result := fusion.classify(model, values):
                row.update(research_label=result[0], model_score=result[1])
            writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--contacts", type=Path)
    parser.add_argument("--estimator", choices=("logistic", "extra_trees"), default="extra_trees")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    model, diagnostics = train_public(args.inputs, args.estimator)
    with (args.output / "held_out.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        columns = ["match", "start", "end", "player_id", "label", "frame", "racket_source"]
        for key in fusion.BLOCKS:
            columns.extend((key, key + "_score"))
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(diagnostics)
    write_json(args.output / "research_model.json", model)
    if args.contacts:
        export(model, args.contacts, args.output / "offline_predictions.csv")
    print(json.dumps({k: model[k] for k in ("intervals_by_match", "coverage", "classes_count", "ablation")}))


if __name__ == "__main__":
    main()
