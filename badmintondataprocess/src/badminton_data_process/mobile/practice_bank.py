"""Offline, pinned FineBadminton-20K importer. No downloaded file is served directly."""

import hashlib
import itertools
import json
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

REVISION = "72cae601e08c83ee8ec7e19f8fd7850e9158af7d"
DATASET = "https://huggingface.co/datasets/iLearn-Lab/Finebadminton-20K"
NAMES = {"viktor-axelsen": "安赛龙", "lei-lan-xi": "雷兰曦"}
AX, LEI = NAMES
STROKES = {
    "net shot": "网前球",
    "cross-court net shot": "勾对角",
    "kill": "杀球",
    "drive": "平抽",
    "drop shot": "吊球",
    "block": "挡球",
    "net lift": "挑球",
    "serve": "发球",
    "push shot": "推球",
    "clear": "高远球",
    "net kill": "扑球",
}
LEVELS = {"A": "主动", "N": "均势", "P": "受压"}


@dataclass(frozen=True)
class Match:
    id: str
    event: str
    day: str
    video: str
    labels: str
    # Exclusive rally index, game number, near player. Never extrapolate across gaps.
    ends: tuple
    excluded: tuple = ()


MATCHES = {
    "0003": Match(
        "china-open-2024-ms-r32-ax-lei",
        "中国公开赛",
        "2024-09-18",
        "caf1434a2fe82b563b2c82cff2128620b8c075fdba5323c488d3a16c8821d337",
        "4b7d414657665f008d33a38ffeedb46a195d8efa1e0df307d37f9110ab0ec50d",
        ((25, 1, AX), (39, 2, LEI), (45, 3, AX), (50, 3, LEI)),
    ),
    "0054": Match(
        "kumamoto-2024-ms-r16-ax-lei",
        "熊本大师赛",
        "2024-11-14",
        "30328e2cf0639c744c9ede5da80e550fbb32b7a79ee09e1e75020942f915e762",
        "5b839a7f66a2a49ad3487aa0431ba67bacafb1556ee8a88ed17d4e9f9a3b7302",
        ((20, 1, LEI), (38, 2, AX)),
        (21, 29, 31, 36, 37),
    ),
}


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024**2), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(hit):
    """Tactical annotation proxy, not an inference confidence or a point winner."""
    kind = hit["Foundational Actions Level"]["hit type"]
    actions = hit["Tactical Semantics Level"]["player actions"]
    low = bool({"passive", "defensive"}.intersection(actions))
    high = kind in ("kill", "net kill") or bool(
        {"intercept", "a high net early shot"}.intersection(actions)
    )
    if high and low or kind not in STROKES or "air-shot" in actions:
        return "?"
    return "A" if high else "P" if low else "N"


def read_match(root, key, match):
    video, labels = root / f"{key}.mp4", root / f"{key}_updated.json"
    if sha(labels) != match.labels or sha(video) != match.video:
        raise ValueError(f"Unverified source {key}")
    data = json.loads(labels.read_text("utf8"))
    if len(data) != match.ends[-1][0]:
        raise ValueError("Unreviewed rally sequence")
    rallies, windows = [], []
    previous = -1
    for i, rally in enumerate(data):
        if i in match.excluded:
            continue
        _, game, near = next(row for row in match.ends if i < row[0])
        far = LEI if near == AX else AX
        hits = rally["hitting"]
        if (
            rally["fps"] != 30
            or rally["video"] != video.name
            or hits[0]["start_frame"] <= previous
        ):
            raise ValueError(f"Source/timeline mismatch {key}/{i}")
        previous = hits[-1]["start_frame"]
        sides = [h["Foundational Actions Level"]["hitter"] for h in hits]
        for h, side in zip(hits, sides):
            player = h["player"].strip().lower().replace(" ", "-")
            if player != {"bottom": near, "top": far}.get(side):
                raise ValueError(f"Identity mismatch {key}/{i}")
        if any(a == b for a, b in itertools.pairwise(sides)):
            raise ValueError("Non-alternating rally")
        ref = {
            "rally_id": f"{key}-{i:03d}",
            "game": game,
            "near": near,
            "far": far,
            "start_frame": hits[0]["start_frame"],
            "end_frame": hits[-1]["end_frame"] + 1,
        }
        rallies.append(ref)
        for j in range(len(hits) - 2):
            group = hits[j : j + 3]
            code = "".join(map(classify, group))
            frames = [h["start_frame"] for h in group]
            if "?" in code or any(
                abs(a["end_frame"] - b["start_frame"]) > 1
                or not 6 <= b["start_frame"] - a["start_frame"] <= 90
                for a, b in itertools.pairwise(group)
            ):
                continue
            side = "near" if sides[j] == "bottom" else "far"
            strokes = [
                STROKES[h["Foundational Actions Level"]["hit type"]] for h in group
            ]
            windows.append(
                dict(
                    **ref,
                    match_id=match.id,
                    source_id=match.video,
                    player=ref[side],
                    opponent=far if side == "near" else near,
                    side=side,
                    frames=frames,
                    strokes=strokes,
                    code=code,
                    index=j,
                )
            )
    return rallies, windows


def baseline(rows, match, player, names=NAMES):
    counts = Counter(w["code"] for w in rows if w["player"] == player)
    totals = {
        "keep": lambda c: c.startswith("AP"),
        "create": lambda c: c[0] != "A",
        "escape": lambda c: c[0] == "P",
    }
    success = {
        "keep": lambda c: c == "APA",
        "create": lambda c: c[1] == "P",
        "escape": lambda c: c[2] == "A",
    }
    for k, eligible in totals.items():
        attempts = sum(n for c, n in counts.items() if eligible(c))
        if attempts:
            yield {
                "id": f"{match.id}/{player}/{k}",
                "kind": "match",
                "k": k,
                "day": match.day,
                "match_id": match.id,
                "player_id": player,
                "player": names[player],
                "scene": f"{match.event} · 对阵 {next(name for key,name in names.items() if key != player)}",
                "total": attempts,
                "success": sum(
                    n for c, n in counts.items() if eligible(c) and success[k](c)
                ),
            }


def compatible(a, b):
    if (
        a["match_id"] == b["match_id"]
        or a["source_id"] == b["source_id"]
        or a["player"] == a["opponent"]
        or any(a[k] != b[k] for k in ("player", "opponent", "side"))
        or a["strokes"][:2] != b["strokes"][:2]
        or a["code"][0] != b["code"][0]
        or {a["code"][2], b["code"][2]} != {"A", "P"}
    ):
        return False

    def intervals(w):
        positions = [round(f * 1000 / w.get("fps", 30)) for f in w["frames"]]
        return [y - x for x, y in itertools.pairwise(positions)]

    return all(
        0 < min(x, y) and abs(x - y) <= 200 for x, y in zip(intervals(a), intervals(b))
    )


def render(video, path, start, stop, fps=30):
    import cv2
    import imageio_ffmpeg

    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{start / fps:.8f}",
            "-i",
            str(video),
            "-frames:v",
            str(stop - start),
            "-an",
            "-vf",
            "scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=960:540:(ow-iw)/2:(oh-ih)/2",
            "-c:v",
            "libx264",
            "-threads",
            "3",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-map_metadata",
            "-1",
            str(path),
        ],
        check=True,
        timeout=40,
    )
    cap = cv2.VideoCapture(str(path))
    try:
        if abs(cap.get(5)-fps) > .05 or sum(1 for _ in iter(cap.grab, False)) != stop - start:
            raise ValueError(f"Invalid clip length: {path}")
    finally:
        cap.release()


def build(root, out):
    out.mkdir(exist_ok=False)
    by_source, sources, records = {}, [], []
    for key, match in MATCHES.items():
        rallies, rows = read_match(root, key, match)
        by_source[key] = rows
        sources.append(
            {
                "match_id": match.id,
                "source_id": match.video,
                "event": match.event,
                "day": match.day,
                "file": f"{key}.mp4",
                "fps": 30,
                "rallies": rallies,
                "windows": len(rows),
                "excluded_indices": list(match.excluded),
                "identity_confirmed": True,
            }
        )
        for player in NAMES:
            records.extend(baseline(rows, match, player))
    pairs = []
    used = set()
    for a in by_source["0003"]:
        for b in by_source["0054"]:
            if not compatible(a, b):
                continue
            keys = {(w["source_id"], f) for w in (a, b) for f in w["frames"]}
            if keys & used:
                continue
            used.update(keys)
            pair = []
            for key, w in (("0003", a), ("0054", b)):
                first, second, third = w["frames"]
                start = max(first - 24, w["start_frame"] - 8)
                end = min(third + 22, w["end_frame"])
                stem = f"{w['rally_id']}-{w['index']}"
                files = {}
                for part, stop in (("preview", second + 1), ("replay", end)):
                    file = out / f"{stem}-{part}.mp4"
                    render(root / f"{key}.mp4", file, start, stop)
                    files[part] = {"name": file.name, "sha256": sha(file)}
                pair.append(dict(**w, start=start, stop=end, files=files))
            pairs.append(pair)
    if not pairs:
        raise ValueError("No eligible pairs")
    manifest = {
        "dataset": DATASET,
        "revision": REVISION,
        "players": NAMES,
        "sources": sources,
        "records": records,
        "pairs": pairs,
    }
    (out / "bank.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), "utf8"
    )
    print(len(pairs), "pairs", [s["windows"] for s in sources])


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source, args.output)
