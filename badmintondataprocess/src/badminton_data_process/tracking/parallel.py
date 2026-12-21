"""Opt-in rally scheduling. No CUDA state or tracking history crosses a process boundary."""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import subprocess
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

LOG = logging.getLogger(__name__)
_progress = None


def devices():
    if os.getenv("BBA_ANALYSIS_FAST") != "1":
        return ()
    ids = os.getenv("CUDA_VISIBLE_DEVICES", "").split(",")
    if not all(d.isdecimal() for d in ids) or len(set(ids)) != len(ids):
        return ()
    # Never expand the service's explicit allow-list.
    return tuple(ids[:2])


def eligible_cards(cards):
    """Admission check for a second lane on a shared server with PCI ordering."""
    if len(cards) < 2 or os.getenv("CUDA_DEVICE_ORDER") != "PCI_BUS_ID":
        return cards
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,memory.free", "--format=csv,noheader,nounits"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        free = {
            index.strip(): int(mb) for index, mb in (line.split(",") for line in result.stdout.splitlines())
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        LOG.warning("Cannot verify secondary GPU memory, using primary device")
        return cards[:1]
    return tuple(card for card in cards if free.get(card, 0) >= 5120)


def _bind(available, progress):
    global _progress
    _progress = progress
    device = available.get(timeout=10)
    os.environ["CUDA_VISIBLE_DEVICES"] = device
    import cv2
    import torch

    cv2.setNumThreads(1)
    torch.set_num_threads(1)
    if torch.cuda.device_count() != 1:
        raise RuntimeError("Cannot isolate tracking device")
    print(f"Tracking pid={os.getpid()} CUDA_VISIBLE_DEVICES={device}", flush=True)


def _run(fn, index, video_path, units, options):
    def report(n, total):
        if total > 0:
            _progress[index] = min(units, n * units // total)

    rows, summary = fn(video_path=video_path, progress_callback=report, **options)
    if summary["status"] != "success":
        raise RuntimeError(f"Tracking failed for {video_path.name}: {summary.get('message')}")
    _progress[index] = units
    return rows, summary


def track_rallies(fn, videos, units, options, callback, *, parallel):
    """Schedule longest rallies first. Merge in input order before downstream analysis."""
    allowed = devices() if parallel else ()
    cards = eligible_cards(allowed)
    total = sum(units)
    if callback:
        callback(0, total)
    other_only = cards and cards[0] != allowed[0]
    if other_only or (len(cards) > 1 and len(videos) > 1):
        ctx = mp.get_context("spawn")
        progress = ctx.Array("q", len(videos))
        available = ctx.Queue()
        for device in cards:
            available.put(device)
        try:
            with ProcessPoolExecutor(
                max_workers=len(cards), mp_context=ctx, initializer=_bind, initargs=(available, progress)
            ) as pool:
                futures = {
                    pool.submit(_run, fn, i, videos[i], units[i], options): i
                    for i in sorted(range(len(videos)), key=units.__getitem__, reverse=True)
                }
                pending = set(futures)
                ordered = [None] * len(videos)
                try:
                    while pending:
                        done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                        for job in done:
                            ordered[futures[job]] = job.result()
                        if callback:
                            callback(sum(progress[:]), total)
                    return ordered
                finally:
                    for job in pending:
                        job.cancel()
        except (RuntimeError, OSError):
            LOG.exception("Parallel tracking stopped, retrying stage on the primary device")
        finally:
            available.close()

    results = []
    completed = 0

    def report(current, _total):
        if callback:
            callback(completed + current, total)

    for video, work in zip(videos, units, strict=True):
        results.append(fn(video_path=video, progress_callback=report, **options))
        completed += work
        if callback:
            callback(completed, total)
    return results
