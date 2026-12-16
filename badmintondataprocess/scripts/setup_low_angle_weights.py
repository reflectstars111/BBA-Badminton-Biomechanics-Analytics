"""Download and verify optional experimental weights without changing the base runtime."""
from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import numpy as np
import torch
from safetensors.torch import save_file

ROOT = Path(__file__).resolve().parents[2] / "weights"
REVISION = "a3760773233a0988c9605259743fbdd87c59d3a3"
URL = f"https://huggingface.co/linfeng302/RacketVision-Models/resolve/{REVISION}/checkpoints/"
POSE = {
    "epoch_300": "e6ad74371259d844b11529a64b09052edaec4277ce9ebeeca64d77b9131a19cd",
    "best_PCK_epoch_90": "faab22d4c8753759a6c6d4b48241e97b560f5a1b4374ba5cd4074932801a51e2",
}
BST_HASH = "2a0c1fa8476870c5b9f9e267252af7a4128c7f8e2aff65f3d35354a7cac12d87"


def verify(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError(f"Unexpected SHA256 for {path.name}")


class _History:
    """Inert placeholder for discarded MMEngine training logs."""


def _ignore_metric(*args):
    return None


def convert(path, output):
    # Resolve the checkpoint's training-history getattr to a no-op. Never
    # import training code or enable general pickle deserialization.
    metadata = [
        (_History, "mmengine.logging.history_buffer.HistoryBuffer"),
        (_ignore_metric, "builtins.getattr"), np.dtype, np.ndarray,
        (np._core.multiarray._reconstruct, "numpy.core.multiarray._reconstruct"),
        (np._core.multiarray.scalar, "numpy.core.multiarray.scalar"),
        np.dtypes.Float64DType, np.dtypes.Float32DType, np.dtypes.Int64DType,
        np.dtypes.Int32DType, np.dtypes.UInt8DType,
    ]
    with torch.serialization.safe_globals(metadata):
        state = torch.load(path, map_location="cpu", weights_only=True, mmap=True)["state_dict"]
    save_file({k: v.contiguous().clone() for k, v in state.items() if not k.endswith("num_batches_tracked")},
              str(output))


def main():
    ROOT.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT) as temp:
        folder = ROOT / "bst"
        folder.mkdir(exist_ok=True)
        bst = folder / "bst_0_JnB_bone_merged_2.pt"
        if not bst.exists():
            import gdown

            part = Path(temp) / bst.name
            gdown.download(id="19PSz33vyOAVHTNWGi_EB0RxbXmtdiq4m", output=str(part))
            verify(part, BST_HASH)
            part.replace(bst)
        verify(bst, BST_HASH)
        print(f"Verified {bst.name}")
        folder = ROOT / "racketvision"
        folder.mkdir(exist_ok=True)
        for name, digest in POSE.items():
            source = folder / f"{name}.pth"
            if not source.exists():
                part = Path(temp) / source.name
                with urlopen(URL + source.name, timeout=90) as response, part.open("wb") as stream:
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        stream.write(chunk)
                verify(part, digest)
                part.replace(source)
            verify(source, digest)
            converted = Path(temp) / f"{name}.safetensors"
            convert(source, converted)
            converted.replace(folder / converted.name)
            print(f"Verified and converted {source.name}")


if __name__ == "__main__":
    main()
