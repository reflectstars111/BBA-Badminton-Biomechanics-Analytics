"""Rally-level diagnostics. These never promote a missing shot to a label."""
from collections import defaultdict

from .agent import SIDES, STROKES, _connected


def windows(rallies):
    """Count overlapping windows once per start, and merge their missing frames."""
    counts = {size: dict(total=0, complete=0, one_missing=0) for size in (3, 5)}
    gaps = defaultdict(lambda: {3: 0, 5: 0})
    for rally in rallies:
        for end, stroke in enumerate(rally, 1):
            for size, summary in counts.items():
                if end < size:
                    continue
                group = rally[end-size:end]
                if any(s.side not in SIDES or s.reason == "击球证据不足" or
                       (s.label == "发球" and i > 0)
                       for i, s in enumerate(group, end-size)):
                    continue
                if not all(_connected(a, b) for a, b in zip(group, group[1:])):
                    continue
                summary["total"] += 1
                missing = [s for s in group if s.label not in STROKES]
                if not missing:
                    summary["complete"] += 1
                elif len(missing) == 1:
                    summary["one_missing"] += 1
                    gap = missing[0]
                    if gap.source != "人工纠正":
                        gaps[gap.stem, gap.rally, gap.frame][size] += 1
    priority = [dict(video_stem=k[0], rally=k[1], frame=k[2], triples=v[3], fives=v[5])
                for k, v in gaps.items()]
    priority.sort(key=lambda r: -(r["triples"] + r["fives"]))
    return {"windows": {str(k): v for k, v in counts.items()}, "priority": priority}


def sequence_flags(rally, evidence):
    """Maximum-weight alternating subsequences in bounded time segments.

    An omitted candidate could be a duplicate *or* evidence of a missing opponent
    shot. Never join across it for counting, and never rewrite the side on a guess.
    """
    flags = {}
    segments = []
    for s in rally:
        if not segments or s.seconds is None or segments[-1][-1].seconds is None or not (
                0 < s.seconds - segments[-1][-1].seconds <= 3.0):
            segments.append([])
        segments[-1].append(s)
    for group in segments:
        scores, parents = [], []
        for i, s in enumerate(group):
            info = evidence.get(s.frame, {})
            weight = (1. + .6 * (s.label in STROKES) + .25 * bool(info.get("racket_source"))
                      + .35 * (info.get("audio_ms") is not None) + 2 * (s.source == "人工纠正"))
            options = [(0., None)]
            for j in range(i-1, -1, -1):
                prev = group[j]
                if s.seconds is None or prev.seconds is None or s.seconds - prev.seconds > 3:
                    break
                if prev.side != s.side and prev.side in SIDES and s.side in SIDES:
                    options.append((scores[j] - .15 * (i-j-1), j))
            best, parent = max(options, key=lambda pair: pair[0])
            scores.append(best + weight)
            parents.append(parent)
        keep = set()
        i = max(range(len(scores)), key=scores.__getitem__)
        while i is not None:
            keep.add(i)
            i = parents[i]
        for i, s in enumerate(group):
            hints = []
            if i not in keep:
                hints.append("交替序列冲突，检查重复或漏拍")
            if s.label not in STROKES and 0 < i < len(group)-1:
                before, after = group[i-1], group[i+1]
                if _connected(before, s) and _connected(s, after):
                    cue = {("网前小球", "杀球"): "挑球", ("杀球", "扑球"): "挡小球",
                           ("平抽", "平抽"): "平抽"}.get((before.label, after.label))
                    if cue:
                        hints.append(f"前后为{before.label}和{after.label}，可核对是否{cue}")
            if hints:
                flags[s.frame] = "。".join(hints)
    return flags
