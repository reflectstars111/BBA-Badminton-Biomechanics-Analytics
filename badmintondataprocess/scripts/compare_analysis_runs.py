"""Compare complete BBA runs without exporting paths, frame contents or account identifiers."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            row.pop("debug_video", None)
            for key in ("video_path", "preview_path", "json_path", "output_path"):
                if row.get(key):
                    row[key] = Path(row[key]).name
            yield row


def compare_csv(left, right):
    changes = Counter()
    count = 0
    differences = 0
    for before, after in zip_longest(rows(left), rows(right)):
        count += 1
        if before == after:
            continue
        differences += 1
        if before is None or after is None:
            changes["missing_row"] += 1
        else:
            changes.update(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return dict(rows=count, differing_rows=differences, differing_fields=dict(changes))


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def measure(run):
    summary = read(run / "analysis_summary.json")
    stages = read(run / "manifest.json")["stages"]
    if summary["status"] != "success" or not stages or stages[-1]["name"] != "demo_rendering":
        raise ValueError("A complete run with rendered demo is required")
    return dict(counts=summary["counts"], seconds={s["name"]: s["duration_seconds"] for s in stages})


def compare(left, right):
    before, after = measure(left), measure(right)
    files = {f.relative_to(base) for base in (left, right) for f in base.rglob("*.csv")}
    required = {
        "rallies.csv",
        "rally_decisions.csv",
        "annotations/player_tracks.csv",
        "annotations/shuttle_tracks.csv",
        "outputs/biomechanics/action_events.csv",
        "outputs/tactics/tactics_summary.csv",
        "outputs/shuttle_3d/trajectory.csv",
    }
    if not required <= {p.as_posix() for p in files}:
        raise ValueError("Missing analysis tables")
    tables = {p.as_posix(): compare_csv(left / p, right / p) for p in sorted(files)}
    clips = {f.name for base in (left, right) for f in (base / "rallies").glob("*.mp4")}
    identical = sum(digest(left / "rallies" / f) == digest(right / "rallies" / f) for f in clips)
    ok = (
        before["counts"] == after["counts"]
        and identical == len(clips)
        and bool(clips)
        and all(not record["differing_rows"] for record in tables.values())
    )
    return dict(
        equal=ok, before=before, after=after, clips=len(clips), identical_clips=identical, tables=tables
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    result = compare(args.before, args.after)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["equal"] else 1)
