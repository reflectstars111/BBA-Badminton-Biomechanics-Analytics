"""Reversible coaching workspace, kept separate from the original extraction."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from badminton_data_process.core.io import read_json
from badminton_data_process.tactics import agent
from badminton_data_process.tactics import initiative
from badminton_data_process.tactics.contact_context import read_contacts, missed_contacts
from badminton_data_process.tactics.exchanges import sequence_flags, windows
from .coach_media import recordings, metadata, inspect_audio, cut_video
from .stroke_fallback import _write_atomic
from .stroke_review import review_candidates
from .trajectory_viewer import viewer_data

LOCK = Lock()
UNKNOWN = "无法判定"
PRESSURE = ("未标注", "近端主动", "均势", "远端主动", "无法判断")
TYPES = (*agent.STROKES, UNKNOWN)


def label(s):
    return s.label if s.label in agent.STROKES else "待确认"


class CoachSession:
    def __init__(self, report):
        self.run = Path(report["run_dir"]).resolve()
        self.blind = bool(report.get("blind_annotation"))
        self.folder = self.run / ("outputs/blind_review" if self.blind else "outputs/coach")
        if self.blind:
            report = {"run_dir": str(self.run), "blind_annotation": True}
        self.media = recordings(self.run)
        self.report = report
        flights = viewer_data(report)["shots"] if report.get("shuttle_3d", {}).get("shots") else []
        candidates = review_candidates(report, flights)
        self.original = {}
        for group in agent._sequence(report, candidates):
            self.original[group[0].stem, group[0].rally] = {s.frame: s for s in group}
        for key in self.media:
            self.original.setdefault(key, {})
        self.keys = list(dict.fromkeys([*self.media, *self.original]))
        if not self.keys:
            raise ValueError("没有可复核的回合。")
        self.evidence = {}
        for row in report.get("biomechanics", {}).get("events", []):
            key = row["video_stem"], str(row["rally_id"])
            self.evidence.setdefault(key, {})[int(row["candidate_frame"])] = row
        self.sound = {}
        self.positions = None
        self.observations = {}
        self.scanned = set()
        self.actions = self._load()
        self.rebuild()

    def _load(self):
        path = self.folder / "review.json"
        return read_json(path)["actions"] if path.is_file() else []

    def index(self, value):
        if value is None or int(value) < 0 or int(value) >= len(self.keys):
            raise ValueError("请选择本次分析中的回合。")
        return self.keys[int(value)]

    def rebuild(self):
        rows = {key: dict(group) for key, group in self.original.items()}
        self.pressure = {}
        self.finished = set()
        for action in self.actions:
            key = (action["stem"], action["rally"])
            if key not in rows:
                raise ValueError("复核记录与回合不匹配。")
            f = action["frame"]
            if action["op"] == "finish":
                self.finished.add(key)
                continue
            self.finished.discard(key)
            if action["op"] == "exclude":
                rows[key].pop(f, None)
                self.pressure.pop((*key, f), None)
            elif action["op"] in ("confirm", "add"):
                rows[key][f] = agent.Stroke(*key, f, action["seconds"], action["side"],
                                           action["label"], "人工纠正", reason=(
                                               "人工标为无法判定" if action["label"] == UNKNOWN else ""))
                self.pressure[(*key, f)] = action["pressure"]
            else:
                self.pressure[(*key, f)] = action["pressure"]
        self.groups = {k: sorted(rows[k].values(), key=lambda s: s.frame) for k in self.keys}
        self.positions = None
        self._assessments = {}
        self._observations_ready = False
        self.coverage = windows(list(self.groups.values()))
        self.gaps = {(r["video_stem"], r["rally"], r["frame"]): (r["triples"], r["fives"])
                     for r in self.coverage["priority"]}

    def finish(self, index, checked):
        key = self.index(index)
        if not self.blind or not checked:
            raise ValueError("请在独立标注模式中先逐帧核对完整回合。")
        group = self.groups[key]
        if any(s.label not in agent.STROKES for s in group):
            raise ValueError("有球种尚未确认，请继续复核。")
        if any(a.side == b.side for a, b in zip(group, group[1:])):
            raise ValueError("相邻击球方相同，请检查漏标或重复标注。")
        self._commit([*self.actions, dict(stem=key[0], rally=key[1], frame=None,
                     op="finish", time=datetime.now(timezone.utc).isoformat())])

    def edit(self, index, frame, op, side=None, stroke=None, pressure="未标注"):
        key = self.index(index)
        if op not in ("exclude", "confirm", "add", "pressure") or pressure not in PRESSURE:
            raise ValueError("无效的操作或主动权标记。")
        if frame is None or not float(frame).is_integer() or int(frame) < 0:
            raise ValueError("请输入非负整数帧号。")
        frame = int(frame)
        group = self.groups[key]
        existing = next((s for s in group if s.frame == frame), None)
        if (existing is not None) == (op == "add"):
            raise ValueError("补拍须选空帧，其他操作须选现有候选。")
        seconds = existing.seconds if existing else None
        if op == "add":
            fps, length = metadata(self.clip(index)["path"])
            if frame >= length:
                raise ValueError("超出回合视频帧数。")
            seconds = frame / fps
        if op in ("confirm", "add"):
            if side not in agent.SIDES or stroke not in TYPES:
                raise ValueError("请选择击球方和球种，无法确定时选择无法判定。")
            if stroke == "发球" and any(s.frame < frame for s in group):
                raise ValueError("发球应位于回合首拍。")
            if group and frame < group[0].frame and group[0].label == "发球":
                raise ValueError("请先复核原首拍的发球标签。")
        action = dict(stem=key[0], rally=key[1], frame=frame, seconds=seconds, op=op,
                      side=side, label=stroke, pressure=pressure, time=datetime.now(timezone.utc).isoformat())
        self._commit([*self.actions, action])

    def undo(self):
        if not self.actions:
            raise ValueError("没有可撤销的工作台操作。")
        self._commit(self.actions[:-1])

    def _commit(self, actions):
        with LOCK:
            if self._load() != self.actions:
                raise ValueError("复核记录已变化，请重新载入比赛。")
            _write_atomic(self.folder / "review.json", {"version": 1, "actions": actions})
            self.actions = actions
            self.rebuild()
            self.sound.clear()

    def assessments(self, key):
        if key not in self._assessments:
            if not self.blind and not self._observations_ready:
                pending = {k: {s.frame for s in group if (*k, s.frame) not in self.scanned}
                           for k, group in self.groups.items()}
                if any(pending.values()):
                    _, observations = read_contacts(self.run, pending)
                    self.observations.update(observations)
                    self.scanned.update((*k, f) for k, frames in pending.items() for f in frames)
                self._observations_ready = True
            self._assessments[key] = initiative.analyze(
                self.groups[key], self.evidence.get(key, {}), self.observations,
                {} if self.blind else self.court_positions(), self.pressure, self.blind,
                self.report.get("initiative_view_model"))
        return self._assessments[key]

    def court_positions(self):
        """Read measured feet only at contact frames of validated court calibrations."""
        from .reporting import _player_point
        if self.positions is not None:
            return self.positions
        ann = self.run / "annotations"
        measured = {}
        by_key = {k: {s.frame for s in group} for k, group in self.groups.items()}
        valid = set()
        for stem, rid in by_key:
            path = ann / "court_calibration" / (Path(stem).name + ".json")
            if path.is_file():
                cal = read_json(path)
                if (cal.get("validated") is True and cal.get("coordinate_unit") == "metre"
                        and Path(cal.get("video_path") or "").stem == stem):
                    valid.add((stem, rid))
        path = ann / "player_tracks.csv"
        if valid and path.is_file():
            with path.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    key = row["video_stem"], row["rally_id"]
                    if (key not in valid or int(row["frame_id"]) not in by_key[key]
                            or row.get("ground_anchor_valid") not in {"1", "True", "true"}
                            or row.get("is_interpolated") not in {"0", "false", "False"}):
                        continue
                    point = _player_point(row, row["player_id"])
                    if point:
                        measured[(*key, point[0], row["player_id"])] = point[2:]
        self.positions = measured
        return measured

    def clip(self, index):
        clip = self.media.get(self.index(index))
        if not clip or not clip["path"].is_file():
            raise ValueError("找不到回合原片。")
        return clip

    def listen(self, index, lag=None):
        key = self.index(index)
        self.sound[key] = inspect_audio(self.clip(index), self.groups[key], lag)
        if not self.blind and self.sound[key]["extra"]:
            fps, _ = metadata(self.clip(index)["path"])
            excluded = {a["frame"] for a in self.actions if a["op"] == "exclude"
                        and (a["stem"], a["rally"]) == key}
            self.sound[key]["missing"] = missed_contacts(
                self.run, key, self.groups[key], self.sound[key]["extra"], fps, excluded)
        return self.sound[key]

    def preview(self, index, frame):
        return cut_video(self.run, [(self.clip(index), int(frame))])

    def table(self, index):
        from badminton_data_process.tactics import rally_review
        from badminton_data_process.tactics.coach_tools import movement
        from badminton_data_process.tactics.reply_review import hint_for
        key = self.index(index)
        audio = self.sound.get(key, {}).get("matches", {})
        evidence = {s.frame: dict(self.evidence.get(key, {}).get(s.frame, {}),
                                  audio_ms=audio.get(s.frame)) for s in self.groups[key]}
        flags = sequence_flags(self.groups[key], evidence)
        estimates = self.assessments(key)
        exchange = rally_review.steps(self,key) if self.report.get("exchange_version") else []
        rows = []
        for i, s in enumerate(self.groups[key]):
            row = estimates[s.frame]
            triple, five = self.gaps.get((*key, s.frame), (0, 0))
            hints = [flags.get(s.frame), row.reason, row.basis, row.result]
            if exchange:
                step = exchange[i]
                if step.review:
                    hints.insert(0,step.caption()+"（"+step.source+"）")
                    if self.report.get("initiative_view_model"):
                        hints.append(evidence[s.frame].get("exchange",{}).get("reason",""))
                if step.stop and step.stop!="片段结束":
                    hints.append("连续复核在此分段，"+step.stop)
            if self.report.get("native04_provisional") and s.source != "人工纠正":
                hint = hint_for(self, key, self.groups[key], i)
                if hint:
                    hints.append(f"站位与节奏提示 {hint['suggestion']}（模型分 {hint['score']:.2f}，次选 {hint['second']}）")
                else:
                    contrast = hint_for(self,key,self.groups[key],i,contrast=True)
                    if contrast:
                        reason = contrast.get("conflict") or "请回看出球方向和触球高度"
                        hints.append(f"易混球复核　{contrast['top']} / {contrast['second']}，{reason}")
                if not exchange or exchange[i].source!="同侧冲突待核":
                    hints.append(evidence[s.frame].get("review_note"))
            if s.label not in agent.STROKES:
                hints.append(s.reason)
            if evidence[s.frame].get("racket_source"):
                hints.append("可见拍头")
            rows.append([s.frame, agent.SIDES.get(s.side, "未知"), label(s), s.source if s.label else "—",
                         f"{triple} / {five}" if triple+five else "—",
                         f"{audio[s.frame]:+d}" if s.frame in audio else "—",
                         movement(self, key, i), (row.level or "—") + (" · 过渡候选" if row.transition else ""),
                         row.after + "（" + row.source + "）" if row.after else "—",
                         "。".join(filter(None, hints))])
        return rows

    def tactics(self, use_model=False):
        # Preserve all barriers, including unassigned and explicitly unknown shots.
        shots = [dict(stem=s.stem, rally=s.rally, first_frame=s.frame, seconds=s.seconds,
                      last_frame_exclusive=s.next_frame, player=s.side, label=s.label, source=s.source,
                      break_after=s.break_after)
                 for group in self.groups.values() for s in group]
        # Original role-level speed estimates cannot follow manual role changes.
        report = {"players": self.report.get("players", [])}
        result = agent.review(report, shots, use_model=use_model)
        if not self.blind:
            from badminton_data_process.tactics.court_knowledge import overview
            result["initiative"] = overview(self)
        return result

    def export(self):
        if self.blind and not self.finished:
            raise ValueError("请先确认至少一个完整回合。")
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"contacts-{uuid4().hex[:8]}.csv"
        labels = {"杀球": "smash", "高远球": "clear", "平抽": "drive", "挑球": "lift", "吊球": "slice",
                  "网前小球": "net_drop", "扑球": "net_kill", "推球": "push", "挡小球": "block"}
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            out = csv.writer(f)
            out.writerow(["video_stem", "rally_id", "reference_frame", "player_id", "stroke_class",
                          "review_status", "stroke_label", "source", "pressure", "annotation_scope", "event_id",
                          "split"] + ([] if self.blind else ["contact_estimate", "contact_reason",
                          "transition_candidate", "transition_followup", "after_state", "after_source", "after_basis"]))
            for key, group in self.groups.items():
                if self.blind and key not in self.finished:
                    continue
                if self.blind and not group:
                    out.writerow([*key, "", "", "", "rejected", "", "无击球", "", "exhaustive", "", "holdout"])
                for s in group:
                    event = self.evidence.get(key, {}).get(s.frame, {})
                    code = labels.get(s.label, "")
                    if self.blind and s.label == "发球":
                        code = "serve"
                    status = "accepted" if s.source == "人工纠正" and code else "pending"
                    row = self.assessments(key)[s.frame]
                    out.writerow([*key, s.frame, s.side, code, status, label(s), s.source,
                                  self.pressure.get((*key, s.frame), "未标注"),
                                  "exhaustive" if self.blind else "prediction_seeded", event.get("event_id", ""),
                                  "holdout" if self.blind else "development"] + ([] if self.blind else
                                  [row.level, row.reason, int(row.transition) if row.level else "", row.result,
                                   row.after, row.source, row.basis]))
                if not self.blind:
                    for frame in sorted(set(self.original[key]) - {s.frame for s in group}):
                        event = self.evidence.get(key, {}).get(frame, {})
                        out.writerow([*key, frame, "", "", "rejected", "", "排除误检", "",
                                      "prediction_seeded", event.get("event_id", ""), "development"] + [""]*7)
        return str(path)
