from __future__ import annotations

import math
from collections import deque
from pathlib import Path

try:
    import cv2
    import numpy as np
    import torch
    import torch.nn as nn
except ImportError:  # pragma: no cover - runtime dependency
    cv2 = None
    np = None
    torch = None
    nn = None


WIDTH = 512
HEIGHT = 288
VIS_THRESHOLD = 0.15

# Post-processing of the heatmap. The network also fires on bright round objects
# in the arena (sponsor logos, arena lights), so the strongest peak is not
# always the shuttle. Candidates are therefore associated with the predicted
# position of an already established track instead of being taken blindly.
CANDIDATE_FLOOR = 0.20
MAX_CANDIDATES = 10
LOCAL_MAX_KERNEL = 7
MOTION_GATE_RATIO = 0.045
MAX_STEP_RATIO = 0.12
MAX_MISSES_BEFORE_RESET = 10


class _Conv2DBlock(nn.Module):
    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.conv = nn.Conv2d(in_dim, out_dim, kernel_size=3, padding="same", bias=False)
        self.bn = nn.BatchNorm2d(out_dim)
        self.relu = nn.ReLU()

    def forward(self, x):
        return self.relu(self.bn(self.conv(x)))


class _Double2DConv(nn.Module):
    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.conv_1 = _Conv2DBlock(in_dim, out_dim)
        self.conv_2 = _Conv2DBlock(out_dim, out_dim)

    def forward(self, x):
        return self.conv_2(self.conv_1(x))


class _Triple2DConv(nn.Module):
    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.conv_1 = _Conv2DBlock(in_dim, out_dim)
        self.conv_2 = _Conv2DBlock(out_dim, out_dim)
        self.conv_3 = _Conv2DBlock(out_dim, out_dim)

    def forward(self, x):
        return self.conv_3(self.conv_2(self.conv_1(x)))


class TrackNet(nn.Module):
    """TrackNetV3 shuttle detector network (U-Net style, multi-frame input).

    Input:  N x (seq_len+1)*3 x 288 x 512  (median frame concat when bg_mode='concat')
    Output: N x seq_len x 288 x 512 sigmoid heatmaps, one per input frame.
    """

    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.down_block_1 = _Double2DConv(in_dim, 64)
        self.down_block_2 = _Double2DConv(64, 128)
        self.down_block_3 = _Triple2DConv(128, 256)
        self.bottleneck = _Triple2DConv(256, 512)
        self.up_block_1 = _Triple2DConv(768, 256)
        self.up_block_2 = _Double2DConv(384, 128)
        self.up_block_3 = _Double2DConv(192, 64)
        self.predictor = nn.Conv2d(64, out_dim, (1, 1))
        self.sigmoid = nn.Sigmoid()

    def forward(self, x):
        x1 = self.down_block_1(x)
        x = nn.MaxPool2d((2, 2), stride=(2, 2))(x1)
        x2 = self.down_block_2(x)
        x = nn.MaxPool2d((2, 2), stride=(2, 2))(x2)
        x3 = self.down_block_3(x)
        x = nn.MaxPool2d((2, 2), stride=(2, 2))(x3)
        x = self.bottleneck(x)
        x = torch.cat([nn.Upsample(scale_factor=2)(x), x3], dim=1)
        x = self.up_block_1(x)
        x = torch.cat([nn.Upsample(scale_factor=2)(x), x2], dim=1)
        x = self.up_block_2(x)
        x = torch.cat([nn.Upsample(scale_factor=2)(x), x1], dim=1)
        x = self.up_block_3(x)
        x = self.predictor(x)
        return self.sigmoid(x)


def _build_model(seq_len: int, bg_mode: str) -> TrackNet:
    if bg_mode == "concat":
        in_dim = (seq_len + 1) * 3
    elif bg_mode == "subtract":
        in_dim = seq_len
    elif bg_mode == "subtract_concat":
        in_dim = seq_len * 4
    else:
        in_dim = seq_len * 3
    return TrackNet(in_dim=in_dim, out_dim=seq_len)


def _largest_blob_center(binary: np.ndarray) -> tuple[float, float] | None:
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    x, y, w, h = cv2.boundingRect(best)
    return x + w / 2.0, y + h / 2.0


def _peak_candidates(
    heatmap: np.ndarray,
    floor: float,
    max_candidates: int = MAX_CANDIDATES,
    kernel: int = LOCAL_MAX_KERNEL,
) -> list[tuple[float, float, float]]:
    """Local maxima of the heatmap as (confidence, x, y), strongest first."""
    if heatmap.size == 0:
        return []
    dilated = cv2.dilate(heatmap, np.ones((kernel, kernel), np.float32))
    mask = (heatmap >= dilated) & (heatmap >= floor)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return []
    values = heatmap[ys, xs]
    order = np.argsort(values)[::-1][:max_candidates]
    return [(float(values[index]), float(xs[index]), float(ys[index])) for index in order]


class TrackNetDetector:
    """ShuttleDetector backed by a trained TrackNetV3 checkpoint.

    Implements `detect_sequence(frames, context)` from the ShuttleDetector
    Protocol: takes a list of BGR frames, runs the multi-frame model over a
    sliding window, and returns one detection dict per frame.
    """

    name = "tracknet"

    def __init__(
        self,
        weights_path: str | Path,
        device: str | None = None,
        vis_threshold: float = VIS_THRESHOLD,
    ) -> None:
        if torch is None or cv2 is None or np is None:
            raise RuntimeError("torch/opencv/numpy required for TrackNetDetector")
        self.weights_path = Path(weights_path)
        self.vis_threshold = vis_threshold
        requested_device = device or "auto"
        if requested_device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "TrackNet CUDA was requested, but torch.cuda.is_available() is false. "
                "Install a CUDA-enabled PyTorch build or select device='cpu'."
            )
        selected_device = (
            "cuda" if requested_device == "auto" and torch.cuda.is_available()
            else "cpu" if requested_device == "auto"
            else requested_device
        )
        self.device = torch.device(selected_device)
        self._model: TrackNet | None = None
        self._seq_len = 3
        self._bg_mode = ""

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        if not self.weights_path.exists():
            raise FileNotFoundError(f"TrackNet weights not found: {self.weights_path}")
        ckpt = torch.load(self.weights_path, map_location="cpu", weights_only=False)
        params = ckpt.get("param_dict", {})
        seq_len = int(params.get("seq_len", 3))
        bg_mode = str(params.get("bg_mode", ""))
        model = _build_model(seq_len, bg_mode)
        model.load_state_dict(ckpt["model"])
        model.eval().to(self.device)
        self._model = model
        self._seq_len = seq_len
        self._bg_mode = bg_mode

    def _build_input(self, frames: list[np.ndarray], median_chw: np.ndarray, start: int) -> np.ndarray:
        """Build one (seq_len+1)*3 x 288 x 512 input window ending at `start`."""
        channels: list[np.ndarray] = [median_chw]
        for i in range(self._seq_len):
            idx = max(0, start - (self._seq_len - 1) + i)
            rgb = cv2.cvtColor(frames[idx], cv2.COLOR_BGR2RGB)
            resized = cv2.resize(rgb, (WIDTH, HEIGHT))
            channels.append(np.moveaxis(resized, -1, 0).astype(np.float32))
        return np.concatenate(channels, axis=0) / 255.0

    def _windows(self, frames, background):
        """Reuse the exact float32 planes from overlapping windows on device."""
        bg = torch.from_numpy(np.ascontiguousarray(background, dtype=np.float32) / 255.0).to(self.device)
        window = deque(maxlen=self._seq_len)
        for frame in frames:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            plane = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32) / 255.0
            current = torch.from_numpy(plane).to(self.device)
            if not window:
                window.extend([current] * self._seq_len)
            window.append(current)
            yield torch.cat([bg, *window], dim=0).unsqueeze(0)

    def detect_sequence(self, frames: list, context: dict | None = None) -> list[dict]:
        """Return one detection dict per frame: {frame_id, x, y, confidence, visibility}."""
        self._ensure_model()
        context = context or {}
        if not frames:
            return []
        width = frames[0].shape[1]
        height = frames[0].shape[0]
        if context.get("low_angle"):
            from badminton_data_process.tracking.shuttle.low_angle import associate, changing_peaks, motion_peaks
            size = context.get("source_size", (width, height))
            fps = context.get("fps", 30.)
            small = [cv2.resize(f, (WIDTH, HEIGHT)) if f.shape[:2] != (HEIGHT, WIDTH) else f for f in frames]
            peaks = self.consensus_peaks(small, context)
            peaks = changing_peaks([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in small], peaks, fps)
            return associate(peaks, size, fps, self.vis_threshold, motion_peaks(small, fps))

        if context.get("prepared"):
            width, height = context["source_size"]
        median = context.get("median")
        if median is None:
            sample = frames[:: max(1, len(frames) // 400)][:400]
            median = np.median(np.stack(sample, axis=0), axis=0).astype(np.uint8)
        median_rgb = median[..., ::-1]  # BGR -> RGB
        median_chw = np.moveaxis(
            cv2.resize(median_rgb, (WIDTH, HEIGHT)), -1, 0
        ).astype(np.float32)

        detections: list[dict] = []
        progress_callback = context.get("progress_callback")
        if callable(progress_callback):
            progress_callback(0, len(frames))
        scale_x = float(width) / WIDTH
        scale_y = float(height) / HEIGHT
        gate_base = max(24.0, MOTION_GATE_RATIO * width)
        max_step = MAX_STEP_RATIO * width
        previous: tuple[float, float] | None = None
        velocity = (0.0, 0.0)
        misses = 0
        with torch.no_grad():
            windows = self._windows(frames, median_chw) if context.get("prepared") else None
            for start in range(len(frames)):
                if windows is None:
                    x = self._build_input(frames, median_chw, start)
                    tensor = torch.from_numpy(x).unsqueeze(0).to(self.device)
                else:
                    tensor = next(windows)
                heatmap = self._model(tensor).squeeze(0)[self._seq_len - 1].cpu().numpy()
                candidates = [
                    (confidence, cx * scale_x, cy * scale_y)
                    for confidence, cx, cy in _peak_candidates(
                        heatmap, min(self.vis_threshold, CANDIDATE_FLOOR)
                    )
                ]

                chosen: tuple[float, float, float] | None = None
                if candidates:
                    if previous is None:
                        strongest = candidates[0]
                        if strongest[0] >= self.vis_threshold:
                            chosen = strongest
                    else:
                        predicted = (previous[0] + velocity[0], previous[1] + velocity[1])
                        gate = gate_base * (1.0 + 0.45 * misses)
                        best_score = -1e9
                        for confidence, cx, cy in candidates:
                            if confidence < self.vis_threshold:
                                continue
                            distance = math.hypot(cx - predicted[0], cy - predicted[1])
                            if distance > gate:
                                continue
                            score = confidence * 3.0 - distance / gate
                            if score > best_score:
                                best_score = score
                                chosen = (confidence, cx, cy)

                if chosen is None:
                    misses += 1
                    if previous is not None:
                        previous = (previous[0] + velocity[0], previous[1] + velocity[1])
                        velocity = (velocity[0] * 0.65, velocity[1] * 0.65)
                        if misses > MAX_MISSES_BEFORE_RESET:
                            previous = None
                            velocity = (0.0, 0.0)
                    detections.append(
                        {"frame_id": start, "x": None, "y": None, "confidence": 0.0, "visibility": 0}
                    )
                else:
                    confidence, cx, cy = chosen
                    if previous is not None:
                        step = (cx - previous[0], cy - previous[1])
                        magnitude = math.hypot(step[0], step[1])
                        if magnitude > max_step and magnitude > 0:
                            step = (step[0] * max_step / magnitude, step[1] * max_step / magnitude)
                        velocity = (
                            0.6 * velocity[0] + 0.4 * step[0],
                            0.6 * velocity[1] + 0.4 * step[1],
                        )
                    previous = (cx, cy)
                    misses = 0
                    detections.append(
                        {
                            "frame_id": start,
                            "x": round(cx, 2),
                            "y": round(cy, 2),
                            "confidence": round(confidence, 3),
                            "visibility": 1,
                        }
                    )
                if callable(progress_callback) and (
                    start + 1 == len(frames) or (start + 1) % 10 == 0
                ):
                    progress_callback(start + 1, len(frames))
        return detections

    def consensus_peaks(self, frames, context):
        """Accumulate all overlapping predictions for each actual frame, never padding votes."""
        self._ensure_model()
        if not frames:
            return []
        if self._bg_mode != "concat":
            raise ValueError("Low-angle TrackNet requires a concat background checkpoint")
        small = [cv2.resize(f, (WIDTH, HEIGHT)) if f.shape[:2] != (HEIGHT, WIDTH) else f for f in frames]
        background = context.get("median")
        if background is None:
            sample = np.linspace(0, len(small) - 1, min(len(small), 101), dtype=int)
            background = np.median(np.stack([small[i] for i in sample]), axis=0).astype(np.uint8)
        background = np.moveaxis(cv2.resize(background, (WIDTH, HEIGHT))[..., ::-1], -1, 0)
        progress = context.get("progress_callback")
        length = self._seq_len
        peaks = []
        pending = {}
        votes = {}
        if progress:
            progress(0, len(small))
        with torch.inference_mode():
            windows = self._windows(small, background) if context.get("prepared") else None
            for end in range(len(small)):
                if windows is None:
                    tensor = torch.from_numpy(self._build_input(small, background, end)).unsqueeze(0)
                else:
                    tensor = next(windows)
                maps = self._model(tensor.to(self.device))[0]
                for head in range(length):
                    index = end - length + head + 1
                    if index < 0:
                        continue
                    if index in pending:
                        pending[index].add_(maps[head])
                        votes[index] += 1
                    else:
                        pending[index] = maps[head].clone()
                        votes[index] = 1
                through = end if end == len(small) - 1 else end - length + 1
                while len(peaks) <= through:
                    i = len(peaks)
                    heatmap = (pending.pop(i) / votes.pop(i)).cpu().numpy()
                    peaks.append(_peak_candidates(heatmap, self.vis_threshold))
                if progress and ((end + 1) % 10 == 0 or end + 1 == len(small)):
                    progress(end + 1, len(small))
        return peaks
