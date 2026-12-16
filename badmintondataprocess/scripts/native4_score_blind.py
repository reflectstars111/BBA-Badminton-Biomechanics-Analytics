"""Score independent, user-exported Native04 V5 review labels without modifying predictions."""

import argparse
from collections import Counter
import json
from pathlib import Path
from scripts.build_native4 import read_rows, save
from badminton_data_process.tactics.initiative import LEVELS


def key(row):
    return row["stem"], int(row["frame"]), row["side"], int(row["source_frame"])


def evaluate(cards, predictions, reviews):
    allowed = {key(c) for c in cards}
    pairs = {key(r): r for r in predictions if key(r) in allowed}
    if len(allowed) != len(cards) or pairs.keys() != allowed:
        raise ValueError("盲评清单与本次预测不一致")
    seen = set()
    rejected = Counter()
    accepted = []
    for row in reviews:
        k = key(row)
        if k in seen or k not in allowed:
            raise ValueError(f"重复或未知样本 {k}")
        seen.add(k)
        target = row["label"]
        if target in ("无法判断", "触球不符"):
            rejected[target] += 1
        elif target in LEVELS:
            accepted.append((pairs[k], target))
        else:
            raise ValueError("无效的主动权标签")

    def score(group):
        out = {"n": len(group)}
        if not group:
            return out
        for col in ("before", "after"):
            errors = [abs(LEVELS.index(r[col]) - LEVELS.index(t)) for r, t in group]
            out[col] = dict(
                exact=sum(e == 0 for e in errors) / len(group),
                mean_absolute_steps=sum(errors) / len(group),
                three_class=sum(
                    (LEVELS.index(r[col]) > 2) - (LEVELS.index(r[col]) < 2)
                    == (LEVELS.index(t) > 2) - (LEVELS.index(t) < 2)
                    for r, t in group
                )
                / len(group),
            )
        return out

    return dict(
        total=len(cards),
        reviewed=len(seen),
        rejected=dict(rejected),
        overall=score(accepted),
        by_side={s: score([(r, t) for r, t in accepted if r["side"] == s]) for s in ("near", "far")},
        by_match={
            tag: score([(r, t) for r, t in accepted if r["tag"] == tag])
            for tag in sorted({r["tag"] for r in pairs.values()})
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--folder", type=Path, default=Path("runs/native4_v1/profiles_v5"))
    args = parser.parse_args()
    result = evaluate(
        json.loads((args.folder / "blind.json").read_text(encoding="utf8")),
        read_rows(args.folder / "audit.csv"),
        json.loads(args.labels.read_text(encoding="utf-8-sig")),
    )
    save(args.folder / "blind_scores.json", result)
    print(result)
