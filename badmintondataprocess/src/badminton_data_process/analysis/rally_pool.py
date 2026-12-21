"""CPU-only physics fits are independent per rally. Keep their original order."""

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor


def ordered_map(fn, inputs):
    if os.getenv("BBA_ANALYSIS_FAST") != "1" or len(inputs) < 3:
        yield from map(fn, inputs)
        return
    with ProcessPoolExecutor(
        max_workers=min(len(inputs), 7, os.cpu_count() or 1),
        mp_context=multiprocessing.get_context("spawn"),
    ) as pool:
        yield from pool.map(fn, inputs)
