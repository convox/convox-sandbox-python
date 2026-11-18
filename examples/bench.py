"""Measure cold create, exec round trip and file-system round trip. Prints p50/p95 in milliseconds."""

from __future__ import annotations

import statistics
import time

from convox_sandbox import Convox


def pct(samples: list[float], p: float) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))]


def timed(fn) -> float:  # type: ignore[no-untyped-def]  # noqa: ANN001
    start = time.perf_counter()
    fn()
    return (time.perf_counter() - start) * 1000


with Convox() as cx:
    start = time.perf_counter()
    sandbox = cx.create(timeout=300)
    create_ms = (time.perf_counter() - start) * 1000
    try:
        exec_ms = [timed(lambda: sandbox.process.exec("true")) for _ in range(30)]
        fs_ms = [timed(lambda: sandbox.fs.list_files("/tmp")) for _ in range(30)]
    finally:
        sandbox.delete()

print(f"cold create: {create_ms:.0f} ms")
for name, samples in (("exec", exec_ms), ("fs list", fs_ms)):
    print(f"{name}: p50 {statistics.median(samples):.0f} ms, p95 {pct(samples, 0.95):.0f} ms")
