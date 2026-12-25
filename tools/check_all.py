"""Run every check CI runs, with the test files spread over a few processes.

    python tools/check_all.py            # everything
    python tools/check_all.py agents crew  # ruff, mypy, node and only the test files whose names contain these words

Each test file has its own database and port, so files do not depend on each other. Most of their time is spent waiting
for the disk, so the number at once follows the free memory, not the processor (CHECK_WORKERS overrides it). Browser files
run at most two at a time, because each one starts a browser and a server. Every test still runs; nothing is retried.
"""

import glob
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_memory() -> float:
    """Gigabytes this machine can still hand out."""
    if sys.platform != "win32":
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *((name, ctypes.c_ulonglong) for name in (
            "total", "available", "total_page", "available_page", "total_virtual", "available_virtual", "extended"))]

    status = Status(length=ctypes.sizeof(Status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("no memory status")
    return status.available / 2**30


def workers() -> int:
    if os.getenv("CHECK_WORKERS"):
        return max(1, int(os.environ["CHECK_WORKERS"]))
    try:
        free = free_memory()
    except (OSError, AttributeError, ValueError):
        free = 1.6  # Safe on a laptop.
    return max(2, min(10, int((free - 0.6) / 0.15)))  # A test process takes about 150 MB; keep room for two browsers.


def run(name: str, command: list[str], shard: str = "") -> tuple[str, int, float, str]:
    started = time.perf_counter()
    env = os.environ | {"CHECK_SHARD": shard}
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return name + (f" ({shard})" if shard else ""), done.returncode, time.perf_counter() - started, done.stdout + done.stderr


def main() -> int:
    sys.stdout.reconfigure(errors="replace")  # A failure may quote characters this console cannot show.
    words = sys.argv[1:]
    files = [path for path in glob.glob("tests/test_*.py", root_dir=ROOT) if not words or any(word in path for word in words)]
    files.sort(key=lambda path: -(ROOT / path).stat().st_size)  # Roughly the longest first.
    jobs: list[tuple] = [("ruff", [sys.executable, "-m", "ruff", "check", "."]), ("mypy", [sys.executable, "-m", "mypy", "signalops"])]
    node = shutil.which("node")
    if node:
        jobs += [(path, [node, "--check", path]) for path in glob.glob("web/*.js", root_dir=ROOT)]
    for path in files:
        # Tests that start the app share nothing, so a long file runs in parts. A browser file's tests share one server.
        parts = 1 if "browser" in path else min(4, 1 + (ROOT / path).read_text(encoding="utf-8").count("\ndef test_") // 10)
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", path]
        jobs += [(path, command, f"{part}/{parts}" if parts > 1 else "") for part in range(1, parts + 1)]
    started = time.perf_counter()
    failed = []
    with ThreadPoolExecutor(workers()) as pool, ThreadPoolExecutor(2) as browsers:
        waiting = [(browsers if "test_browser" in job[0] else pool).submit(run, *job) for job in jobs]
        for name, code, seconds, output in (item.result() for item in as_completed(waiting)):
            if name.startswith("tests"):
                lines = [line for line in output.splitlines() if " passed" in line or " failed" in line or " error" in line]
                print(f"{'ok  ' if code == 0 else 'FAIL'} {name} {seconds:.0f}s {lines[-1].strip('= ') if lines else ''}", flush=True)
            if code:
                failed.append((name, output))
    for name, output in failed:
        print(f"\n===== {name} =====\n{output[-6000:]}")
    print(f"\n{len(jobs) - len(failed)}/{len(jobs)} checks passed in {time.perf_counter() - started:.0f}s" + ("" if node else ". Node was not found, so the scripts were not checked."))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
