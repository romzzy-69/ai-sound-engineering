"""Runs independent work on a few threads. NumPy, SciPy and Numba release Python's lock while they work.

Results come back in order and never depend on timing, so renders stay repeatable.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor


class Cancelled(Exception):
    """The user stopped the job."""


stop = threading.Event()  # set to end the running job at its next processing step


def check() -> None:
    if stop.is_set():
        raise Cancelled


CORES = os.cpu_count() or 1
WORKERS = 6 if CORES >= 12 else min(4, CORES)  # kept low because each job can hold a whole song in memory


def each(work: Callable, *items: Iterable, done: Callable[[int], None] = lambda count: None) -> list:
    """`done` hears how many have finished, for progress."""
    check()
    lock, finished = threading.Lock(), 0

    def one(*args):
        nonlocal finished
        result = work(*args)
        with lock:
            finished += 1
            done(finished)
        return result

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(one, *items))
