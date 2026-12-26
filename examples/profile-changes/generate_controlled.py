"""Create fresh, controlled CPU-time and retained-allocation profile examples.

This is an explicit demonstration producer, not part of the analyzer or a
general-purpose profiler. Never pass it real application code or artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
import tracemalloc
from typing import Any, Callable


MAX_CPU_ATTEMPTS = 12


def _measure_cpu(work: Callable[[int], None], rounds: int) -> int:
    """Measure one bounded contiguous CPU interval even on a coarse clock.

    Some Windows thread CPU clocks do not tick during small workloads.
    Increase the controlled work only when the clock has not advanced.
    Report the actual elapsed thread CPU nanoseconds over all attempts,
    never invent a minimum positive tick or switch to wall-clock time.
    """
    start = time.thread_time_ns()
    for _ in range(MAX_CPU_ATTEMPTS):
        work(rounds)
        end = time.thread_time_ns()
        if end < start:
            raise RuntimeError("CPU clock moved backwards")
        if end > start:
            return end - start
        rounds *= 2
    raise RuntimeError("CPU clock did not advance within bounded controlled workload")


def cpu_capture(rounds: int) -> list[dict[str, Any]]:
    def hash_block(count: int) -> None:
        for i in range(count):
            hashlib.sha256(str(i).encode()).digest()

    def format_block(count: int) -> None:
        for i in range(count):
            f"{i:08d}"

    records = []
    for name, work, initial in (("hash_block", hash_block, rounds), ("format_block", format_block, 1500)):
        weight = _measure_cpu(work, initial)
        records.append({"frames": ["controlled_workload", name], "weight": weight})
    return records

def allocate_payloads(count: int) -> list[bytearray]:
    return [bytearray(4096) for _ in range(count)]


def retained_capture(count: int) -> list[dict[str, Any]]:
    allocation_line = allocate_payloads.__code__.co_firstlineno + 1
    own_file = allocate_payloads.__code__.co_filename
    tracemalloc.start(16)
    try:
        held = allocate_payloads(count)
        snapshot = tracemalloc.take_snapshot()
        # Only the selected controlled source line; no inference about full
        # process RSS, allocations outside it, or unretained events.
        records = [
            {"frames": [f"{frame.filename}:{frame.lineno}" for frame in row.traceback], "weight": row.size}
            for row in snapshot.statistics("traceback")
            if any(frame.filename == own_file and frame.lineno == allocation_line for frame in row.traceback)
        ]
        if len(held) != count or not records:
            raise RuntimeError("Controlled allocation observation unavailable")
        return records
    finally:
        tracemalloc.stop()


def save(path: Path, metric: str, rows: list[dict[str, Any]]) -> None:
    payload = {"schema": "coverwhy-folded-profile-v1", "metric": metric, "complete": True, "stacks": rows}
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=True, indent=2)
        stream.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path, help="Fresh local output directory; existing directories refused")
    args = parser.parse_args()
    args.new_directory.mkdir()
    for label, rounds, count in (("before", 1500, 2), ("after", 4500, 8)):
        save(args.new_directory / f"cpu-{label}.json", "cpu-time-ns", cpu_capture(rounds))
        save(args.new_directory / f"retained-{label}.json", "retained-bytes", retained_capture(count))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
