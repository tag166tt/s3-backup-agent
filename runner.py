import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import random
import sys
from typing import List

from prometheus_client import Counter, Gauge, Histogram, start_http_server


# ----------------------------
# Env helpers
# ----------------------------
def env(name: str, default: str | None = None) -> str | None:
    """Gets an environment variable or returns a default value.

    Args:
        name: The name of the environment variable.
        default: The default value to return if the environment variable is not set or empty.

    Returns:
        The value of the environment variable, or the default value if it's not set or empty.
    """
    v = os.getenv(name)
    return v if v is not None and v != "" else default


def env_int(name: str, default: int) -> int:
    """Gets an environment variable as an integer.

    Args:
        name: The name of the environment variable.
        default: The default value to return if the environment variable is not set.

    Returns:
        The environment variable value as an integer.

    Raises:
        SystemExit: If the environment variable exists but is not a valid integer.
    """
    v = env(name)
    if v is None:
        return default
    try:
        return int(v)
    except ValueError:
        raise SystemExit(f"Invalid int for {name}: {v!r}")


# ----------------------------
# Metrics
# ----------------------------
# Labels kept small/controlled (folder basename) to avoid high-cardinality issues.
backup_runs_total = Counter(
    "backup_runs_total",
    "Number of backup runs by folder and result",
    ["folder", "result"],  # result: success|failure
)

backup_run_duration_seconds = Histogram(
    "backup_run_duration_seconds",
    "Duration of a backup run per folder",
    ["folder"],
)

backup_in_progress = Gauge(
    "backup_in_progress",
    "Number of backup runs currently in progress",
)

backup_last_success_timestamp = Gauge(
    "backup_last_success_timestamp",
    "Unix timestamp of the last successful batch",
)

backup_last_batch_duration_seconds = Gauge(
    "backup_last_batch_duration_seconds",
    "Duration of the last completed batch (seconds)",
)

backup_last_batch_success = Gauge(
    "backup_last_batch_success",
    "Whether the last batch succeeded (1) or failed (0)",
)

backup_discovered_folders = Gauge(
    "backup_discovered_folders",
    "Number of discovered folders under BACKUP_DATA_ROOT",
)


# ----------------------------
# Scheduling helpers
# ----------------------------
def parse_hhmm(s: str) -> tuple[int, int]:
    """Parses a "HH:MM" string into hours and minutes.

    Args:
        s: The time string in "HH:MM" format.

    Returns:
        A tuple of (hours, minutes).

    Raises:
        SystemExit: If the format is invalid or values are out of range.
    """
    try:
        hh, mm = s.split(":")
        h = int(hh)
        m = int(mm)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
        return h, m
    except Exception:
        raise SystemExit(f"Invalid BACKUP_DAILY_UTC value {s!r}. Use HH:MM (e.g. 02:30).")


def seconds_until_next_daily_utc(h: int, m: int) -> float:
    """Calculates seconds until the next occurrence of a daily UTC time.

    Args:
        h: Hour (0-23).
        m: Minute (0-59).

    Returns:
        The number of seconds until the next occurrence of HH:MM UTC.
    """
    now = datetime.now(timezone.utc)
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


# ----------------------------
# Folder discovery
# ----------------------------
def discover_folders() -> List[Path]:
    """Discovers subdirectories under BACKUP_DATA_ROOT that should be backed up.

    Excludes folders listed in the BACKUP_EXCLUDE environment variable.

    Returns:
        A list of Path objects for the discovered folders.

    Raises:
        SystemExit: If BACKUP_DATA_ROOT doesn't exist or is not a directory,
            or if no folders are found.
    """
    root = Path(env("BACKUP_DATA_ROOT", "/data"))
    if not root.exists() or not root.is_dir():
        raise SystemExit(f"Data root does not exist or is not a directory: {root}")

    exclude = {x.strip() for x in (env("BACKUP_EXCLUDE", "") or "").split(",") if x.strip()}

    folders: List[Path] = []
    for p in sorted(root.iterdir()):
        if p.is_dir() and p.name not in exclude:
            folders.append(p)

    if not folders:
        raise SystemExit(f"No folders found under {root} (check mounts / exclusions).")

    backup_discovered_folders.set(len(folders))
    return folders


# ----------------------------
# Runner
# ----------------------------
HEALTH_FILE = Path(env("HEALTHCHECK_FILE", "/tmp/last_success"))


async def run_one(folder: Path, sem: asyncio.Semaphore) -> int:
    """Performs a backup of a single folder by calling the encryption script.

    The process involves:
    1. Running `encrypt.py` which zips and encrypts the folder.
    2. Updating metrics and health check file based on the result.

    Args:
        folder: The Path to the folder to back up.
        sem: An asyncio Semaphore to limit concurrency.

    Returns:
        0 if successful, 1 if failed.
    """
    # Update if your encryption script/module name differs
    cmd = ["python", "encrypt.py", str(folder)]
    folder_label = folder.name

    async with sem:
        backup_in_progress.inc()
        start = datetime.now(timezone.utc)

        print(f"[{start.isoformat()}] START folder={folder_label} path={folder} cmd={' '.join(cmd)}")

        with backup_run_duration_seconds.labels(folder=folder_label).time():
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()

        end = datetime.now(timezone.utc)
        rc = proc.returncode

        # Prefix output so logs stay readable under concurrency
        prefix = f"[{folder_label}] "
        if out:
            for line in out.decode(errors="replace").splitlines(True):
                sys.stdout.write(prefix + line)
        if err:
            for line in err.decode(errors="replace").splitlines(True):
                sys.stderr.write(prefix + line)

        if rc == 0:
            backup_runs_total.labels(folder=folder_label, result="success").inc()
            status = "OK"
        else:
            backup_runs_total.labels(folder=folder_label, result="failure").inc()
            status = "FAIL"

        print(f"[{end.isoformat()}] END   folder={folder_label} status={status} rc={rc}")

        backup_in_progress.dec()
        return rc


async def run_batch(folders: List[Path]) -> int:
    """Runs a batch of backups for a list of folders.

    Args:
        folders: A list of Paths to folders to back up.

    Returns:
        The total count of failed backups in this batch.
    """
    max_conc = env_int("BACKUP_MAX_CONCURRENCY", 4)
    sem = asyncio.Semaphore(max(1, max_conc))

    batch_start = datetime.now(timezone.utc)
    results = await asyncio.gather(
        *[asyncio.create_task(run_one(folder, sem)) for folder in folders],
        return_exceptions=False,
    )
    batch_end = datetime.now(timezone.utc)

    duration = (batch_end - batch_start).total_seconds()
    backup_last_batch_duration_seconds.set(duration)

    ok = all(rc == 0 for rc in results)
    backup_last_batch_success.set(1 if ok else 0)

    if ok:
        # Heartbeat for Docker HEALTHCHECK
        HEALTH_FILE.write_text(datetime.now(timezone.utc).isoformat())
        backup_last_success_timestamp.set(datetime.now(timezone.utc).timestamp())

    return 0 if ok else 1


async def main_async() -> int:
    """The main asynchronous entry point of the runner.

    Handles discovery, scheduling (either one-shot, interval, or daily),
    and execution of backup batches.

    Returns:
        0 on success (or when in daemon mode), or non-zero on error.
    """
    # Start metrics server
    metrics_port = env_int("METRICS_PORT", 8000)
    start_http_server(metrics_port, addr="0.0.0.0")
    print(f"Prometheus metrics listening on 0.0.0.0:{metrics_port}/metrics")

    mode_interval = env("BACKUP_INTERVAL_SECONDS")
    mode_daily = env("BACKUP_DAILY_UTC")

    if bool(mode_interval) == bool(mode_daily):
        print(
            "Set exactly ONE scheduling env var:\n"
            "  - BACKUP_INTERVAL_SECONDS=<seconds>\n"
            "  - BACKUP_DAILY_UTC=HH:MM (UTC)\n",
            file=sys.stderr,
        )
        return 2

    folders = discover_folders()
    print("Discovered folders:")
    for f in folders:
        print(f"  - {f}")

    jitter = max(0, env_int("BACKUP_JITTER_SECONDS", 0))
    if jitter:
        j = random.randint(0, jitter)
        print(f"Initial jitter sleep: {j}s")
        await asyncio.sleep(j)

    if mode_interval:
        interval = env_int("BACKUP_INTERVAL_SECONDS", 3600)
        if interval < 10:
            print("BACKUP_INTERVAL_SECONDS must be >= 10", file=sys.stderr)
            return 2

        while True:
            rc = await run_batch(folders)
            if rc != 0:
                print("One or more backups failed in this batch.", file=sys.stderr)
            await asyncio.sleep(interval)

    # Daily UTC
    h, m = parse_hhmm(mode_daily)
    while True:
        secs = seconds_until_next_daily_utc(h, m)
        print(f"Sleeping until next daily run (UTC {h:02d}:{m:02d}) in {int(secs)}s")
        await asyncio.sleep(secs)

        rc = await run_batch(folders)
        if rc != 0:
            print("One or more backups failed in this batch.", file=sys.stderr)


def main() -> int:
    """The synchronous entry point that runs the asyncio loop.

    Returns:
        The exit code.
    """
    try:
        return asyncio.run(main_async())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
