"""Build a separate Native04 V5 snapshot from V4 without rewriting prior observations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
import shutil

from scripts.build_native4 import read_rows, write_rows, save
from scripts.native4_profiles import export_case, publish
from badminton_data_process.tactics.contact_context import read_contacts
from badminton_data_process.tactics.player_coach import profile, for_drill
from badminton_data_process.tactics.view_bias import adjusted, fit
from badminton_data_process.webui.coach_session import CoachSession


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def extract(run, tag, split, lookup, report):
    events = report["biomechanics"]["events"]
    targets = defaultdict(set)
    for event in events:
        targets[event["video_stem"], event["rally_id"]].add(event["candidate_frame"])
    _, contacts = read_contacts(run, targets)
    mapping = report["player_map"]
    for event in events:
        stem = event["video_stem"]
        ex = event["exchange"]
        if not ex["level"]:
            continue
        side = ex["side"]
        f = ex["frame"]
        obs = contacts.get((stem, event["rally_id"], f, side))
        if obs is None or abs(obs.height - ex["height"]) > 0.001:
            raise ValueError(f"姿态或球点与原报告不符 {stem} {f}")
        near = mapping["by_stem"][stem]["index"]
        person = mapping["names"][near ^ int(side == "far")] if near is not None else ""
        yield dict(
            tag=tag,
            split=split,
            person=person,
            stem=stem,
            frame=f,
            source_frame=event["source_frame"],
            side=side,
            source=ex["source"],
            before=ex["level"],
            height=obs.height,
            wrist=obs.wrist,
            shot=ex.get("shot", ""),
            path="../" + lookup[stem]["path"],
            obs=obs,
            exchange=ex,
        )


def metrics(rows):
    result = {}
    for tag in sorted({r["tag"] for r in rows}):
        group = [r for r in rows if r["tag"] == tag]
        record = dict(
            split=group[0]["split"],
            changed=sum(r["before"] != r["after"] for r in group),
            sensitive=sum(r["sensitive"] for r in group),
        )
        for side in ("near", "far"):
            side_rows = [r for r in group if r["side"] == side]
            record[side] = dict(n=len(side_rows))
            for col in ("before", "after"):
                record[side][col] = dict(
                    low=sum(r[col].endswith("被动") for r in side_rows),
                    active=sum(r[col].endswith("主动") for r in side_rows),
                )
        for col in ("before", "after"):
            for kind in ("low", "active"):
                x, y = (record[k][col][kind] / record[k]["n"] for k in ("near", "far"))
                record[f"{col}_{kind}_gap"] = round(100 * abs(x - y), 2)
        result[tag] = record
    return result


def blind_sample(rows):
    # Uniform within match/end. No predictions, changes or confidence enter selection.
    rng = random.Random(20261213)
    groups = defaultdict(list)
    for r in rows:
        if r["split"] in ("val", "test") and r["source"] == "原候选":
            groups[r["tag"], r["side"]].append(
                {k: r[k] for k in ("stem", "frame", "side", "path", "source_frame")}
            )
    cards = []
    for key in sorted(groups):
        g = groups[key]
        cards.extend(rng.sample(g, min(25, len(g))))
    rng.shuffle(cards)
    return cards


def build(base):
    src, dest = base / "profiles_v4", base / "profiles_v5"
    dest.mkdir(exist_ok=True)
    lookup = {Path(x["path"]).stem: x for x in read_rows(base / "segments.csv")}
    reports, rows = {}, []
    for item in read_rows(base / "sources.csv"):
        tag = item["source_id"]
        run = src / tag
        reports[tag] = load(run / "webui_report.json")
        rows.extend(extract(run, tag, item["split"], lookup, reports[tag]))
    model = fit(rows)
    save(dest / "view_model.json", model)
    for r in rows:
        ex = r.pop("exchange")
        state, detail = adjusted(r.pop("obs"), r["side"], model)
        ex.update(level=state.level, reason=state.reason, view=dict(before=r["before"], **detail))
        r.update(after=state.level, reason=state.reason, **detail)
    write_rows(dest / "audit.csv", rows)
    original = [r for r in rows if r["source"] == "原候选"]
    summary = dict(all=metrics(rows), original=metrics(original))
    save(dest / "metrics.json", summary)
    players, evidence, turns = {}, [], {}
    for tag, report in reports.items():
        folder = dest / tag
        (folder / "annotations").mkdir(exist_ok=True, parents=True)
        for file in ("rallies.csv", "annotations/player_tracks.csv", "annotations/shuttle_tracks.csv"):
            shutil.copyfile(src / tag / file, folder / file)
        report.update(run_dir=str(folder.resolve()), initiative_view_model=model)
        save(folder / "webui_report.json", report)
        turns[tag] = report["player_map"]["turns"]
        session = CoachSession(report)
        for name in report["player_map"]["names"]:
            info, cases = profile(session, name)
            clips = []
            for c in cases:
                clip = export_case(c, lookup, name, info["opp"])
                clip["drill"] = for_drill(info, c)
                changes = []
                for step in c.window:
                    event = session.evidence[session.keys[c.n]].get(step.hit.frame, {})
                    v = event.get("exchange", {}).get("view")
                    if v and step.hit.source != "人工纠正" and step.level != v["before"]:
                        changes.append(
                            f'{step.hit.frame} 帧 {v["before"]}→{step.level}'
                            + ("（敏感）" if v["sensitive"] else "")
                        )
                if changes:
                    clip["note"] = " · ".join(
                        filter(None, [clip["note"], "机位校正 " + "，".join(changes)])
                    )
                clips.append(clip)
            evidence.extend(clips)
            players[name] = dict(**info, tag=tag, turns=turns[tag], clips=clips)
    publish(dest, players, read_rows(src / "sides.csv"), evidence, turns, adjusted=True)
    cards = blind_sample(rows)
    save(dest / "blind.json", cards)
    for file, payload in [("audit", dict(rows=rows, summary=summary)), ("blind", cards)]:
        template = Path(__file__).with_name(f"native4_{file}.html")
        (dest / (file + ".html")).write_text(
            template.read_text(encoding="utf8").replace(
                "__PAYLOAD__", json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
            ),
            encoding="utf8",
        )
    print("候选拍", len(rows), "盲评", len(cards))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("runs/native4_v1"))
    build(parser.parse_args().base)
