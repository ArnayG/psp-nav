"""Process limits for the zone and university build entry points."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

GIB = 1024 ** 3
MEMORY_RESERVE = 4 * GIB
MEMORY_PER_PROCESS = 2 * GIB
DEFAULT_JOBS = min(4, getattr(os, "process_cpu_count", os.cpu_count)() or 1)


def positive_jobs(value):
    try:
        jobs = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("jobs must be a positive integer") from None
    if jobs < 1:
        raise argparse.ArgumentTypeError("jobs must be a positive integer")
    return jobs


def available_memory():
    if sys.platform == "darwin":
        try:
            pressure = subprocess.check_output(["/usr/bin/memory_pressure", "-Q"], text=True, timeout=2)
            total = re.search(r"The system has (\d+)", pressure)
            free = re.search(r"memory free percentage: (\d+)%", pressure)
            if total and free:
                return int(total[1]) * int(free[1]) // 100
        except (OSError, subprocess.SubprocessError):
            pass
    elif sys.platform.startswith("linux"):
        try:
            available = int(re.search(r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
        except (OSError, TypeError, ValueError):
            return 0
        # On cgroup v2, the host can have more memory available than this process is allowed to use.
        root = Path("/sys/fs/cgroup")
        try:
            groups = Path("/proc/self/cgroup").read_text().splitlines()
            group = next((line.split(":", 2)[2] for line in groups if line.startswith("0::")), "/")
            current = root / group.lstrip("/")
            for directory in (current, *current.parents):
                if directory != root and root not in directory.parents:
                    break
                limit = directory / "memory.max"
                if limit.is_file() and (maximum := limit.read_text().strip()) != "max":
                    available = min(available, int(maximum) - int((directory / "memory.current").read_text()))
        except (OSError, ValueError):
            return 0
        return available
    return 0


def worker_limit(requested, tasks):
    """Keep estimated process use below available memory minus a 4 GiB reserve."""
    if requested <= 1 or tasks <= 1:
        return 1
    affordable = (available_memory() - MEMORY_RESERVE) // MEMORY_PER_PROCESS
    return max(1, min(requested, tasks, affordable))
