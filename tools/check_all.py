"""Run every check CI runs, with the test files spread over a few processes.

    python tools/check_all.py            # everything
    python tools/check_all.py agents crew  # ruff, mypy, node and only the test files whose names contain these words

Each test file has its own database and port, so files do not depend on each other. Browser files run at most two at a
time, because each one starts a browser and a server. Every test still runs; nothing is skipped or retried.
"""

import glob
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKERS = int(os.getenv("CHECK_WORKERS", "4"))
BROWSERS = threading.Semaphore(2)


def run(name: str, command: list[str]) -> tuple[str, int, float, str]:
    browser = "test_browser" in name or "test_interactions" in name
    if browser:
        BROWSERS.acquire()
    started = time.perf_counter()
    try:
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        if browser:
            BROWSERS.release()
    return name, done.returncode, time.perf_counter() - started, done.stdout + done.stderr


def main() -> int:
    words = sys.argv[1:]
    files = [path for path in glob.glob("tests/test_*.py", root_dir=ROOT) if not words or any(word in path for word in words)]
    files.sort(key=lambda path: ("browser" not in path, -(ROOT / path).stat().st_size))  # The longest first.
    jobs = [("ruff", [sys.executable, "-m", "ruff", "check", "."]), ("mypy", [sys.executable, "-m", "mypy", "signalops"])]
    node = shutil.which("node")
    if node:
        jobs += [(path, [node, "--check", path]) for path in glob.glob("web/*.js", root_dir=ROOT)]
    jobs += [(path, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", path]) for path in files]
    started = time.perf_counter()
    failed = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, code, seconds, output in pool.map(lambda job: run(*job), jobs):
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
