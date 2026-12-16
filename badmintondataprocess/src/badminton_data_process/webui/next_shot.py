"""Build interactive local replay, prediction practice and training logs from CoachSession."""

from __future__ import annotations

import argparse
import hashlib
import math
import json
import os
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from badminton_data_process.tactics.turns import TOPICS, breakdown, pairings, turns
from badminton_data_process.tactics.agent import STROKES
from badminton_data_process.core.io import read_json
from .coach_media import metadata, full_video
from .coach_session import CoachSession


def lineup(session, alias, side, changes, confirmed):
    if session.report.get("player_map") and not confirmed:
        return session.report["player_map"]
    if not confirmed:
        return None
    alias = (alias or "").strip()
    if not alias or len(alias) > 40 or alias == "对手" or side not in ("near", "far"):
        raise ValueError("请确认自己的名称和首段站位。")
    try:
        swaps = [int(s) for s in (changes or "").replace("，", ",").split(",") if s.strip()]
    except ValueError as exc:
        raise ValueError("换边序号须用逗号分隔。") from exc
    if swaps != sorted(set(swaps)) or any(s < 2 or s > len(session.keys) for s in swaps):
        raise ValueError("换边序号应递增，且在第二段至末段之间。")
    near = int(side == "far")
    by = {}
    for i, (stem, rid) in enumerate(session.keys, 1):
        if i in swaps:
            near = 1 - near
        if stem in by and by[stem]["index"] != near:
            raise ValueError("多个回合共用片段编号，无法按片段换边。")
        by[stem] = {"index": near}
    return dict(names=[alias, "对手"], by_stem=by)


def _record(session, turn, clip, fps, media):
    feet = session.court_positions()
    positions = [feet.get((*turn.key, f, turn.side)) for f in turn.frames]
    distances = []
    for a, b in zip(positions, positions[1:]):
        distances.append(round(math.dist(a, b), 2) if a and b else None)
    return dict(
        id=f"{turn.n}-{turn.frames[0]}",
        stem=turn.key[0],
        rally=turn.key[1],
        side=turn.side,
        media=media,
        fps=fps,
        start=clip["start"],
        f=turn.frames,
        levels=turn.levels,
        shots=turn.shots,
        manual=turn.manual,
        flags=turn.risk,
        chain=turn.chain,
        prior=turn.incoming_seconds,
        travel=distances,
        view=turn.views,
        sources=[s.source for s in turn.window],
        confirmed=[bool(s.hit.label) for s in turn.window],
    )


def build(sessions, mapping=None):
    people = []
    files = []
    for session in sessions:
        if session.blind:
            raise ValueError("盲标模式不创建预测页。")
        roles = mapping or session.report.get("player_map")
        tag = session.report.get("run_id") or session.run.name
        fingerprint = hashlib.sha256(str(session.run).encode()).hexdigest()[:16]
        rows = turns(session, mapping=roles)
        clips = {}
        for name in roles["names"] if roles else ["近端", "远端"]:
            own = [t for t in rows if t.name == name]
            if not own:
                continue
            contents = []
            index = {}
            for t in own:
                if t.key not in clips:
                    clip = session.clip(t.n)
                    path = clip["path"].resolve()
                    fps, length = metadata(path)
                    if not session.report.get("native04_provisional"):
                        path = Path(full_video(session.run, clip)[0])
                    if path not in files:
                        files.append(path)
                    clips[t.key] = (clip, fps, files.index(path), length)
                clip, fps, media, length = clips[t.key]
                if not 0 <= t.frames[0] < t.frames[-1] < length:
                    raise ValueError(f"{t.key[0]} 触球帧超出视频边界")
                item = _record(session, t, clip, fps, media)
                index[t.n, t.frames[0]] = item["id"]
                contents.append(item)
            pairs = (
                [
                    dict(
                        ids=[index[t.n, t.frames[0]] for t in (pair.left, pair.right)],
                        caution=pair.caution,
                        common=pair.common,
                        gaps=pair.gaps,
                    )
                    for pair in pairings(own)
                ]
                if roles
                else []
            )
            people.append(
                dict(
                    name=name,
                    opp=own[0].opponent,
                    tag=tag,
                    match=fingerprint,
                    id=fingerprint + "-" + name,
                    mapped=bool(roles),
                    rows=contents,
                    pairs=pairs,
                    stats=breakdown(own),
                    edits=len(session.actions),
                )
            )
    if not people:
        raise ValueError("没有可用的连续三拍，请先复核触球和断点。")
    return people, files


def render(people, urls):
    template = Path(__file__).with_name("next_shot.html").read_text(encoding="utf8")
    template = template.replace(
        "__CAMERA_SCRIPT__", Path(__file__).with_name("paired_views.js").read_text(encoding="utf8")
    )
    payload = json.dumps(
        dict(people=people, media=urls, topics=TOPICS, strokes=STROKES),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    return template.replace("__DATA__", payload.replace("<", "\\u003c"))


def export_page(session, alias, side, changes, confirmed):
    roles = lineup(session, alias, side, changes, confirmed)
    people, files = build([session], roles)
    folder = session.folder / "next_shot"
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / f"next-shot-{uuid4().hex[:10]}.html"
    path.write_text(render(people, [p.as_uri() for p in files]), encoding="utf8")
    return str(path)


def serve(people, files, port):
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse
    import uvicorn

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    page = render(people, [f"/media/{i}" for i in range(len(files))])

    @app.get("/")
    def index():
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/media/{i}")
    def media(i: int):
        if not 0 <= i < len(files):
            raise HTTPException(status_code=404)
        return FileResponse(files[i])

    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, default=Path("runs/native4_v1/next_shot"))
    parser.add_argument("--serve", type=int, metavar="PORT")
    args = parser.parse_args()
    paths = args.reports or [
        Path(f"runs/native4_v1/profiles_v5/v{i}/webui_report.json") for i in range(1, 5)
    ]
    sessions = [
        CoachSession(dict(read_json(path), run_dir=str(path.resolve().parent))) for path in paths
    ]
    people, files = build(sessions)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    def url(p):
        if p.drive != out.drive:
            return p.as_uri()
        return quote(Path(os.path.relpath(p, out)).as_posix())

    urls = list(map(url, files))
    (out / "index.html").write_text(render(people, urls), encoding="utf8")
    manifest = dict(
        version=1,
        kind="experimental",
        people=len(people),
        clips=len(files),
        candidates=sum(len(p["rows"]) for p in people),
        complete=sum(p["stats"]["complete"] for p in people),
        pairs=sum(len(p["pairs"]) for p in people),
        review_pairs=sum(c["caution"] for p in people for c in p["pairs"]),
        stats=[dict(name=p["name"], tag=p["tag"], **p["stats"]) for p in people],
    )
    (out / "summary.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(out, {k: v for k, v in manifest.items() if k != "stats"}, flush=True)
    if args.serve:
        serve(people, files, args.serve)


if __name__ == "__main__":
    main()
