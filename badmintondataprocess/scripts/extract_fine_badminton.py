"""Extract research-only Fine-Badminton interval features. See docs/low_angle_fusion.md."""
import argparse
import csv
import json
import math
from collections import deque
from pathlib import Path

import cv2
import numpy as np
import torch
import onnxruntime as ort
import rtmlib

from badminton_data_process.analysis.biomechanics.racket import detect_head, load_rackets, match_pose
from badminton_data_process.tracking.player.pose import COCO_KEYPOINT_NAMES
from badminton_data_process.tracking.shuttle.tracknet import TrackNetDetector

LABELS = {"Lift": "lift", "High Clear": "clear", "Flat Clear": "clear",
          "Drive": "drive", "Net Shot": "net_drop", "Soft Net Shot": "net_drop",
          "Drop Shot": "slice", "Smash(Full-length)": "smash", "Short Smash": "smash",
          "Jump Smash": "smash"}
ROLES = {"Upper Half": "far", "Lower Half": "near"}


def athlete(boxes, width, height, role):
    # Broadcast singles, fixed view from behind the baseline.
    candidates = []
    for box in boxes:
        x1, y1, x2, y2 = map(float, box[:4])
        edge = abs((x1 + x2) / width / 2 - .5)
        feet = y2 / height
        size = (y2 - y1) / height
        if edge > .34 or size < .095 or not .22 < feet < 1.01:
            continue
        if role == "far" and feet > .61 or role == "near" and feet < .46:
            continue
        target = .39 if role == "far" else .73
        candidates.append((abs(feet - target) + .5 * edge - .4 * size, box[:4]))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def pose(body, image, box):
    k, s = body.pose_model(image, bboxes=np.array([box]))
    pts = [dict(name=n, x=float(x), y=float(y), confidence=float(c))
           for n, (x, y), c in zip(COCO_KEYPOINT_NAMES, k[0], s[0], strict=True)]
    wrists = {p["name"].split("_")[0]: (p["x"], p["y"]) for p in pts
              if p["name"].endswith("_wrist") and p["confidence"] >= .35}
    return json.dumps(pts, separators=(",", ":")), wrists


def track(detector, images):
    if (detector._seq_len, detector._bg_mode) != (8, "concat"):
        raise ValueError("Expected the eight-frame concat TrackNet checkpoint")
    small = np.stack([cv2.resize(im, (512, 288)) for im in images])
    x = torch.from_numpy(small).to(detector.device).flip(-1).permute(0, 3, 1, 2)
    bg = x.median(0).values
    batches = len(images) // 8
    inputs = torch.cat([bg.expand(batches, -1, -1, -1), x.reshape(batches, 24, 288, 512)], 1)
    with torch.autocast("cuda", enabled=detector.device.type == "cuda"):
        maps = detector._model(inputs.float() / 255.).flatten(0, 1)
    values, positions = maps.flatten(1).max(1)
    h, w = images[0].shape[:2]
    return {i: (p % 512 * w / 512, p // 512 * h / 288, v)
            for i, (v, p) in enumerate(zip(values.tolist(), positions.tolist())) if v >= .15}


def turn(balls, i):
    if i - 2 not in balls or i + 2 not in balls:
        return 0.
    point = np.array(balls[i][:2])
    a = np.array(balls[i - 2][:2]) - point
    b = np.array(balls[i + 2][:2]) - point
    return max(0., float(a @ b) / max(1., np.linalg.norm(a) * np.linalg.norm(b)))


def extract(images, first, fps, role, body, detector, rackets, start, end):
    h, w = images[14].shape[:2]
    box = athlete(body.det_model(images[14]), w, h, role)
    if box is None:
        return {}
    height = float(box[3] - box[1])
    balls = track(detector, images)
    candidates = []
    for anchor in (8, 13, 18):
        _, wrists = pose(body, images[anchor], box)
        for i, xy in balls.items():
            if not wrists or abs(i - anchor) > 2 or not start <= first + i <= end:
                continue
            distance = min(math.dist(pt, xy[:2]) for pt in wrists.values()) / height
            candidates.append((distance - .17 * turn(balls, i) + .008 * abs(i - 16), i))
    gap, contact = min(candidates, default=(1., 16))
    if gap > .70:
        return {}
    center = balls[contact][:2]
    players = []
    step = min(6, max(1, round(.10 * fps)))
    for i in (contact - step, contact + step, contact):
        points, wrists = pose(body, images[i], box)
        players.append(dict(frame_id=first+i, timestamp=(first+i)/fps, bbox_y1=float(box[1]),
                            bbox_y2=float(box[3]), pose_keypoints_json=points))
    if not wrists or min(math.dist(pt, center) for pt in wrists.values()) > .58 * height:
        return {}
    im = images[contact]
    poses = rackets.detect(im, center, w/3) if rackets else []
    matched = match_pose(poses, center, wrists, height)
    event = dict(candidate_frame=first+contact)
    if matched:
        head, event["racket_keypoints_json"] = matched
    else:
        head = detect_head(im, center, wrists, height)
    if head:
        event.update(racket_head_x=head.x, racket_head_y=head.y, racket_hand=head.hand,
                     racket_source="RacketVision" if matched else "ellipse_shaft",
                     racket_head_score=head.score)
    shuttles = [dict(frame_id=first+i, timestamp=(first+i)/fps, visibility=True,
                     x=x, y=y, confidence=score) for i, (x, y, score) in balls.items()]
    return dict(event=event, players=players, shuttles=shuttles)


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("video", "annotations", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--match", type=int, required=True)
    parser.add_argument("--weights", default="../weights/tracknet/ckpts/TrackNet_best.pt")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--skip", type=int, default=0, help="Skip this many mapped actions.")
    args = parser.parse_args()
    with args.annotations.open(encoding="utf-8-sig", newline="") as handle:
        rows = sorted(csv.DictReader(handle), key=lambda row: int(row["start"]))
    ort.set_default_logger_severity(3)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    detector = TrackNetDetector(args.weights, device=device)
    detector._ensure_model()
    body = rtmlib.Body(mode="balanced", backend="onnxruntime", device=device)
    rackets = load_rackets()
    cap = cv2.VideoCapture(str(args.video))
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not cap.isOpened() or not fps:
        raise OSError(args.video)
    print(f"{fps=} {device=} RacketVision={bool(rackets)}", flush=True)
    buffer = deque(maxlen=32)
    frame = -1
    prev = -10000
    rally = count = usable = mapped = 0
    try:
        with args.output.open("x", encoding="utf-8") as out:
            for row in rows:
                start, end = int(row["start"]), int(row["end"])
                if start - prev > fps * 1.5:
                    rally += 1
                prev = end
                if row["label"] not in LABELS or row["location"] not in ROLES:
                    continue
                role = ROLES[row["location"]]
                first = (start + end) // 2 - 16
                if first < 0:
                    continue
                mapped += 1
                if mapped <= args.skip:
                    continue
                while frame < first + 31:
                    if not cap.grab():
                        raise EOFError(f"Missing frame {frame+1}")
                    frame += 1
                    if frame >= first:
                        ok, im = cap.retrieve()
                        if not ok:
                            raise EOFError(frame)
                        buffer.append(im)
                result = extract(list(buffer), first, fps, role, body, detector, rackets, start, end)
                usable += bool(result)
                result.update(match=args.match, rally=rally, start=start, end=end,
                              label=LABELS[row["label"]], player_id=role)
                out.write(json.dumps(result, allow_nan=False) + "\n")
                count += 1
                if count % 25 == 0:
                    out.flush()
                    print(count, usable, frame, flush=True)
                if args.limit and count >= args.limit:
                    break
    finally:
        cap.release()
    print(count, usable, "complete")


if __name__ == "__main__":
    main()
