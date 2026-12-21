"""Partition a known YOLOX graph at its existing post-processing boundary.

No training, quantization, threshold changes or approximate NMS. The build step
requires onnx. Production only needs onnxruntime and the two derived graphs.
"""

import json
import logging
import os
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import numpy as np

YOLOX = "3dea6513388889f0fff4b77bf7a26013600321b9eb9ceb0e9a400a82572f5f23"
POSE = "5c0a4bf67953e6d2ac43ce15e77dc9d5d354ae18430a47d2c5963a7bc5683e3c"
BOUNDARY = ["1458", "1460"]


def digest(path):
    with Path(path).open("rb") as source:
        h = sha256()
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


def build(model, dest):
    if digest(model) != YOLOX:
        raise ValueError("Unsupported YOLOX model")
    import onnx

    dest.mkdir(parents=True, exist_ok=True)
    paths = [dest / name for name in ("yolo.onnx", "nms.onnx")]
    onnx.utils.extract_model(str(model), str(paths[0]), ["input"], BOUNDARY)
    onnx.utils.extract_model(str(model), str(paths[1]), BOUNDARY, ["dets", "labels"])
    metadata = dict(source=YOLOX, graphs=[digest(p) for p in paths])
    (dest / "split.json").write_text(json.dumps(metadata), encoding="utf-8")


def overlaps_court(box, mask):
    """Bound all possible SimCC ankle coordinates, including their rounded mean."""
    x1, y1, x2, y2 = map(float, box)
    # rtmlib 0.0.16 RTMPose, 192x256. Its affine crop pads the box by 1.25
    # and expands the short axis to 3:4. Retain a two-pixel rounding guard.
    if not (x1 < x2 and y1 < y2):
        return True
    height = max(y2 - y1, (x2 - x1) * 4 / 3) * 1.25
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    h, w = mask.shape[:2]
    left = max(0, min(w - 1, int(cx - height * 0.375) - 2))
    top = max(0, min(h - 1, int(cy - height * 0.5) - 2))
    right = max(1, min(w, int(cx + height * 0.375) + 3))
    bottom = max(1, min(h, int(cy + height * 0.5) + 3))
    return bool(mask[top:bottom, left:right].any())


class CourtPose:
    def __init__(self, body, root):
        import onnxruntime as ort

        self.body = body
        paths = [root / name for name in ("yolo.onnx", "nms.onnx")]
        metadata = json.loads((root / "split.json").read_text(encoding="utf-8"))
        if (
            version("rtmlib") != "0.0.16"
            or body.one_stage
            or tuple(body.pose_model.model_input_size) != (192, 256)
            or digest(body.det_model.session._model_path) != YOLOX
            or digest(body.pose_model.session._model_path) != POSE
            or metadata != dict(source=YOLOX, graphs=[digest(p) for p in paths])
        ):
            raise ValueError("Unsupported pose runtime or changed weights")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.net = ort.InferenceSession(str(paths[0]), options, providers=["CUDAExecutionProvider"])
        if self.net.get_providers()[0] != "CUDAExecutionProvider":
            raise RuntimeError("Detector CUDA provider unavailable")
        self.nms = ort.InferenceSession(str(paths[1]), options, providers=["CPUExecutionProvider"])

    def __call__(self, frame, mask):
        det = self.body.det_model
        image, ratio = det.preprocess(frame)
        tensor = np.ascontiguousarray(image.transpose(2, 0, 1)[None], dtype=np.float32)
        raw = self.net.run(BOUNDARY, {"input": tensor})
        outputs = self.nms.run(["dets"], dict(zip(BOUNDARY, raw, strict=True)))
        boxes = det.postprocess(outputs[0], ratio)
        if len(boxes):
            boxes = [box for box in boxes if overlaps_court(box, mask)]
            if not boxes:
                return np.empty((0, 17, 2)), np.empty((0, 17))
        # Preserve Body's full-image fallback if the detector itself found nothing.
        return self.body.pose_model(frame, bboxes=boxes)


def load_split(body):
    root = os.getenv("BBA_ANALYSIS_DETECTOR")
    if root and os.getenv("BBA_ANALYSIS_FAST") == "1":
        try:
            return CourtPose(body, Path(root))
        except Exception:
            logging.getLogger(__name__).exception("Using original pose graph")
    return None


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    build(args.model, args.dest)
