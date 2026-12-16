"""Inference for the two RacketVision checkpoints, without compiled OpenMMLab extensions.

RTMDet-M and RTMPose-M parameters follow the authors' RacketPose inference configs.
Only converted tensor files are opened by the pipeline.
"""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from safetensors import SafetensorError
from safetensors.torch import load_file


class _Network:
    def __init__(self, path, device):
        try:
            self.w = load_file(str(path), device=device)
        except SafetensorError as exc:
            raise ValueError(f"Invalid RacketVision weights: {path}") from exc
        self.device = device

    def image(self, array, rgb=False):
        x = torch.from_numpy(array).to(self.device).float()
        x = (x - x.new_tensor([103.53, 116.28, 123.675])) / x.new_tensor([57.375, 57.12, 58.395])
        if rgb:
            x = x.flip(-1)
        return x.permute(0, 3, 1, 2)

    def conv(self, x, name, stride=1):
        weight = self.w[name + ".conv.weight"]
        x = F.conv2d(x, weight, stride=stride, padding=weight.shape[-1] // 2,
                     groups=x.shape[1] // weight.shape[1])
        bn = name + ".bn."
        return F.silu(F.batch_norm(x, self.w[bn + "running_mean"], self.w[bn + "running_var"],
                                   self.w[bn + "weight"], self.w[bn + "bias"]))

    def raw(self, x, name):
        weight = self.w[name + ".weight"]
        return F.conv2d(x, weight, self.w[name + ".bias"], padding=weight.shape[-1] // 2)

    def csp(self, x, name, residual=False):
        main = self.conv(x, name + ".main_conv")
        short = self.conv(x, name + ".short_conv")
        for i in range(10):
            block = f"{name}.blocks.{i}."
            if block + "conv1.conv.weight" not in self.w:
                break
            y = self.conv(main, block + "conv1")
            y = self.conv(y, block + "conv2.depthwise_conv")
            y = self.conv(y, block + "conv2.pointwise_conv")
            main = y + main if residual else y
        output = torch.cat((main, short), 1)
        if name + ".attention.fc.weight" in self.w:
            output = output * F.hardsigmoid(self.raw(output.mean((2, 3), keepdim=True), name + ".attention.fc"))
        return self.conv(output, name + ".final_conv")

    def backbone(self, x):
        for i in range(3):
            x = self.conv(x, f"backbone.stem.{i}", 2 if i == 0 else 1)
        outputs = []
        for i in range(1, 5):
            stage = f"backbone.stage{i}"
            x = self.conv(x, stage + ".0", 2)
            if i == 4:
                x = self.conv(x, stage + ".1.conv1")
                x = torch.cat([x] + [F.max_pool2d(x, k, 1, k // 2) for k in (5, 9, 13)], 1)
                x = self.conv(x, stage + ".1.conv2")
            x = self.csp(x, stage + (".2" if i == 4 else ".1"), residual=i != 4)
            outputs.append(x)
        return outputs[1:]

    def boxes(self, image):
        features = self.backbone(self.image(image[None]))
        for i in range(2):
            features[2-i] = self.conv(features[2-i], f"neck.reduce_layers.{i}")
            pair = torch.cat((F.interpolate(features[2-i], scale_factor=2), features[1-i]), 1)
            features[1-i] = self.csp(pair, f"neck.top_down_blocks.{i}")
        for i in range(2):
            down = self.conv(features[i], f"neck.downsamples.{i}", 2)
            features[i+1] = self.csp(torch.cat((down, features[i+1]), 1), f"neck.bottom_up_blocks.{i}")
        boxes = []
        for i, feature in enumerate(features):
            x = self.conv(feature, f"neck.out_convs.{i}")
            predictions = []
            for kind in ("cls", "reg"):
                y = self.conv(x, f"bbox_head.{kind}_convs.{i}.0")
                y = self.conv(y, f"bbox_head.{kind}_convs.{i}.1")
                predictions.append(self.raw(y, f"bbox_head.rtm_{kind}.{i}")[0])
            cls, reg = predictions
            score = cls[0].sigmoid()
            iy, ix = torch.where(score >= .25)
            distance = reg[:, iy, ix].exp()
            coords = torch.stack((ix - distance[0], iy - distance[1], ix + distance[2],
                                  iy + distance[3]), 1) * (8 << i)
            boxes.append(torch.cat((coords, score[iy, ix, None]), 1))
        return torch.cat(boxes).cpu().numpy()

    def pose(self, images):
        def norm(x, name):
            rms = x.square().mean(-1, keepdim=True).sqrt().clamp_min(1e-5)
            return x / rms * w[name + ".g"]

        w = self.w
        x = self.backbone(self.image(images, rgb=True))[-1]
        x = self.raw(x, "head.final_layer").flatten(2)
        x = F.linear(norm(x, "head.mlp.0"), w["head.mlp.1.weight"])
        gau = F.silu(F.linear(norm(x, "head.gau.ln"), w["head.gau.uv.weight"]))
        u, v, z = gau.split([512, 512, 128], dim=-1)
        q, k = (z.unsqueeze(2) * w["head.gau.gamma"] + w["head.gau.beta"]).unbind(2)
        attn = F.relu(q @ k.transpose(1, 2) / math.sqrt(128)).square()
        x = x * w["head.gau.res_scale.scale"] + F.linear(u * (attn @ v), w["head.gau.o.weight"])
        sx, ix = F.linear(x, w["head.cls_x.weight"]).max(-1)
        sy, iy = F.linear(x, w["head.cls_y.weight"]).max(-1)
        return torch.stack((ix / 2, iy / 2, torch.minimum(sx, sy)), -1).cpu().numpy()


class RacketVision:
    def __init__(self, folder: Path, device="auto"):
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.det = _Network(folder / "epoch_300.safetensors", device)
        self.pose = _Network(folder / "best_PCK_epoch_90.safetensors", device)

    @torch.inference_mode()
    def detect(self, image, center, side):
        """Inspect a crop centered on the ball. Return original image coordinates."""
        origin = np.asarray(center) - side / 2
        ratio = side / 640
        patch = _crop(image, origin, ratio, 640)
        candidates = self.det.boxes(patch)
        if not len(candidates):
            return []
        boxes = candidates[:, :4].copy()
        boxes[:, 2:] -= boxes[:, :2]
        keep = cv2.dnn.NMSBoxes(boxes.tolist(), candidates[:, 4].tolist(), .25, .5)
        crops, metadata = [], []
        for i in np.asarray(keep).flatten()[:6]:
            x, y, w, h = boxes[i]
            size = 1.25 * max(w, h) * ratio
            if size < 12:
                continue
            start = origin + np.array([x + w/2, y + h/2]) * ratio - size / 2
            crops.append(_crop(image, start, size / 256, 256))
            metadata.append((start, size / 256, float(candidates[i, 4])))
        if not crops:
            return []
        result = []
        for points, (start, factor, score) in zip(self.pose.pose(np.stack(crops)), metadata):
            points[:, :2] = start + points[:, :2] * factor
            result.append((points, score))
        return result


def _crop(image, start, scale, size):
    transform = np.array([[scale, 0., start[0]], [0., scale, start[1]]])
    return cv2.warpAffine(image, transform, (size, size), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderValue=(114, 114, 114))
