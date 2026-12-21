"""Bounded TrackNet preparation, preserving the original sample indices and pixel median."""

from __future__ import annotations

from tempfile import TemporaryFile

import cv2
import numpy as np


def pixel_median(samples, shape):
    """Match np.median(..., axis=0).astype(uint8), including even sample counts."""
    n, size = samples.shape
    out = np.empty(size, np.uint8)
    for i in range(0, size, 32768):
        block = samples[:, i : i + 32768]
        if isinstance(block, np.ndarray):
            middle = np.median(block, axis=0).astype(np.uint8)
        else:
            # Bound auxiliary sort indices to one tile. Widen before averaging.
            values = block.T.contiguous().sort(dim=1).values
            middle = values[:, n // 2]
            if n % 2 == 0:
                middle = (middle.short() + values[:, n // 2 - 1]) // 2
            middle = middle.byte().cpu().numpy()
        out[i : i + block.shape[1]] = middle
    return out.reshape(shape)


def prepare_frames(capture, size, device, work_dir):
    import torch

    count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    h = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    w = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    if min(count, h, w) <= 0:
        raise RuntimeError("Invalid rally metadata")
    stride = max(1, count // 400)
    n = min(400, len(range(0, count, stride)))
    shape = (n, h * w * 3)
    frames = []
    with TemporaryFile(dir=work_dir) as tmp:
        samples = None
        if device.type == "cuda" and torch.cuda.mem_get_info(device)[0] > n * shape[1] + 3 * 1024**3:
            try:
                samples = torch.empty(shape, dtype=torch.uint8, device=device)
            except torch.cuda.OutOfMemoryError:
                pass
        if samples is None:
            samples = np.memmap(tmp, mode="w+", dtype=np.uint8, shape=shape)
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            index = len(frames)
            if index % stride == 0 and index // stride < n:
                dest = samples[index // stride]
                if isinstance(samples, np.ndarray):
                    dest[:] = frame.reshape(-1)
                else:
                    dest.copy_(torch.from_numpy(frame.reshape(-1)))
            # Median is calculated before resizing. Only model-sized frames
            # need to stay in memory for the overlapping temporal windows.
            frames.append(cv2.resize(frame, size))
        if len(frames) != count:
            raise RuntimeError(f"Decoded {len(frames)} of {count} rally frames")
        median = pixel_median(samples, (h, w, 3))
        del dest, samples
    return frames, median
