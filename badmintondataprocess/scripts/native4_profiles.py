"""Infer side changes from Native04 poses, then attach one opening lineup per recording."""

from pathlib import Path
from collections import defaultdict
import argparse
import json
import csv
import shutil

import cv2
import numpy as np

from scripts.build_native4 import read_rows, write_rows, save
from badminton_data_process.tactics.player_coach import profile, for_drill
from badminton_data_process.webui.coach_session import CoachSession
from badminton_data_process.tactics.kit_roles import kit, assign


def extract(base):
    feats = defaultdict(list)
    for row in read_rows(base / "pose.csv"):
        path = base / row["image"]
        img = cv2.imread(str(path))
        if img is None:
            continue
        h, w = img.shape[:2]
        label = base / row["image"].replace("images", "labels").replace(".jpg", ".txt")
        if not label.is_file():
            continue
        sides = {}
        for line in label.read_text(encoding="utf-8").splitlines():
            values = list(map(float, line.split()))
            k = np.asarray(values[5:]).reshape(-1, 3) * [w, h, 1]
            sides[int(values[0])] = kit(img, k)
        if sides.get(0) is not None and sides.get(1) is not None:
            feats[row["source_id"] + "_" + row["rally_id"]].append(np.r_[sides[0], sides[1]])
    return {stem: np.median(x, axis=0).tolist() for stem, x in feats.items()}


def build_map(rows, features, names):
    stems = [Path(r["path"]).stem for r in rows]
    roles = assign([features.get(stem) for stem in stems])
    mapping = dict(names=names, by_stem=dict(zip(stems, roles)), turns=[])
    previous = None
    for stem, item in mapping["by_stem"].items():
        if item["index"] is not None:
            if previous is not None and item["index"] != previous:
                mapping["turns"].append(stem)
            previous = item["index"]
    return mapping


def export_case(case, rows, name, opponent):
    first, last = case.window[0], case.window[-1]
    stem = first.hit.stem
    row = rows[stem]
    start = first.hit.frame
    seconds = (int(row["start_frame"]) + start) // 30
    captions = []
    for e in case.window:
        player = name if e.side == case.side else opponent
        captions.append(player + " " + e.caption().split("端 ", 1)[-1] + f" [{e.hit.frame}]")
    return dict(
        name=name,
        kind=case.kind,
        side=case.side,
        stem=stem,
        start=start,
        end=last.hit.frame,
        time=f"{seconds//60:02d}:{seconds%60:02d}",
        path="../" + row["path"],
        note=case.note,
        text=" → ".join(captions),
    )


def build(base, reference=None):
    dest = base / "profiles_v4"
    dest.mkdir(exist_ok=True)
    features = extract(base)
    save(dest / "features.json", features)
    seeds = json.loads(Path(__file__).with_name("native4_lineups.json").read_text(encoding="utf-8"))
    segments = read_rows(base / "segments.csv")
    players, side_rows, evidence, turns = {}, [], [], {}
    for source in read_rows(base / "sources.csv"):
        tag = source["source_id"]
        names = seeds.get(source["sha256"], [tag + "首段近端", tag + "首段远端"])
        rows = sorted(
            (row for row in segments if row["source_id"] == tag), key=lambda row: int(row["start_frame"])
        )
        mapping = build_map(rows, features, names)
        mapping["seeded"] = source["sha256"] in seeds
        turns[tag] = mapping["turns"]
        for stem, item in mapping["by_stem"].items():
            i = item["index"]
            side_rows.append(
                dict(
                    stem=stem,
                    near=names[i] if i is not None else "",
                    far=names[1 - i] if i is not None else "",
                    **item,
                )
            )
        old = base / "rally_v3" / tag
        new = dest / tag
        (new / "annotations").mkdir(parents=True, exist_ok=True)
        for filename in (
            "rallies.csv",
            "annotations/player_tracks.csv",
            "annotations/shuttle_tracks.csv",
        ):
            shutil.copyfile(old / filename, new / filename)
        report = json.loads((old / "webui_report.json").read_text(encoding="utf-8"))
        report.update(run_dir=str(new.resolve()), player_map=mapping)
        save(new / "webui_report.json", report)
        session = CoachSession(report)
        lookup = {Path(row["path"]).stem: row for row in rows}
        for name in names:
            info, cases = profile(session, name)
            clips = [
                dict(**export_case(c, lookup, name, info["opp"]), drill=for_drill(info, c))
                for c in cases
            ]
            evidence.extend(clips)
            players[name] = dict(**info, tag=tag, turns=mapping["turns"], clips=clips)
    publish(dest, players, side_rows, evidence, turns, reference)


def publish(dest, players, side_rows, evidence, turns, reference=None, adjusted=False):
    save(dest / "players.json", players)
    write_rows(dest / "sides.csv", side_rows)
    with (dest / "evidence.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames="name kind side stem start end time path note text drill".split()
        )
        writer.writeheader()
        writer.writerows(evidence)
    page = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    if adjusted:
        page = page.replace("按首段阵容和服装色差归人",'<a href="audit.html">机位校正对照与盲评</a>　·　V5')
    payload = json.dumps(players, ensure_ascii=False).replace("<", "\\u003c")
    (dest / "index.html").write_text(page.replace("__PLAYERS__", payload), encoding="utf-8")
    summary = dict(
        turns=turns,
        segments=len(side_rows),
        mapped=sum(bool(r["near"]) for r in side_rows),
        players=len(players),
        evidence=len(evidence),
    )
    if reference:
        expected = {r["stem"]: (r["near"], r["far"]) for r in read_rows(reference)}
        actual = {r["stem"]: (r["near"], r["far"]) for r in side_rows}
        summary["reference_rows"] = len(expected)
        summary["differences"] = sorted(
            s for s in expected.keys() | actual.keys() if expected.get(s) != actual.get(s)
        )
    save(dest / "evaluation.json", summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("runs/native4_v1"))
    parser.add_argument(
        "--reference", type=Path, help="Optional check after export. Never used for prediction."
    )
    args = parser.parse_args()
    build(args.base, args.reference)
