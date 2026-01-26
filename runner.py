import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import sys
from typing import List

from prometheus_client import start_http_server

from env import env, env_bool, env_int
from metrics import (
    backup_compression_ratio,
    backup_discovered_folders,
    backup_in_progress,
    backup_last_batch_duration_seconds,
    backup_last_batch_success,
    backup_last_success_timestamp,
    backup_retention_deleted_objects_total,
    backup_retention_errors_total,
    backup_retention_last_run_timestamp,
    backup_run_duration_seconds,
    backup_runs_total,
    backup_source_bytes_total,
    backup_upload_bytes_total,
    backup_upload_duration_seconds,
    backup_upload_failures_total,
    observe_error,
)
from s3 import apply_retention_for_prefix, make_s3_client


# ----------------------------
# Scheduling helpers
# ----------------------------
def parse_hhmm(s: str) -> tuple[int, int]:
    """Parses a "HH:MM" string into hours and minutes."""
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
    """Calculates seconds until the next occurrence of a daily UTC time."""
    now = datetime.now(timezone.utc)
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


# ----------------------------
# Folder discovery
# ----------------------------
def discover_folders() -> List[Path]:
    """Discovers subdirectories under BACKUP_DATA_ROOT that should be backed up."""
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
# Encrypt.py metrics ingestion
# ----------------------------
def ingest_encrypt_metrics(line: str) -> None:
    """
    Parse "METRIC {...}" lines emitted by encrypt.py and update Prometheus metrics
    in THIS long-running runner process.
    """
    if not line.startswith("METRIC "):
        return

    try:
        payload = json.loads(line[len("METRIC ") :])
        name = payload.get("name")
        value = payload.get("value")
        labels = payload.get("labels") or {}
        folder = labels.get("folder", "unknown")

        if value is None:
            return

        v = float(value)

        if name == "backup_upload_bytes":
            backup_upload_bytes_total.labels(folder=folder).inc(v)

        elif name == "backup_upload_duration_seconds":
            backup_upload_duration_seconds.labels(folder=folder).observe(v)

        elif name == "backup_source_bytes":
            backup_source_bytes_total.labels(folder=folder).inc(v)

        elif name == "backup_compression_ratio":
            backup_compression_ratio.labels(folder=folder).set(v)

        # Optional metrics currently emitted by encrypt.py but not exposed in metrics.py:
        # - backup_zip_bytes
        # - backup_zip_duration_seconds
        # - backup_encrypt_bytes
        # - backup_encrypt_duration_seconds
        # If you add Prometheus metrics for them later, map them here.
        else:
            return

    except Exception:
        # Never fail a backup because of a malformed metrics line
        return


# ----------------------------
# Runner
# ----------------------------
HEALTH_FILE = Path(env("HEALTHCHECK_FILE", "/tmp/last_success"))


async def run_one(folder: Path, sem: asyncio.Semaphore) -> int:
    """Performs a backup of a single folder by calling the encryption script."""
    cmd = ["python", "encrypt.py", str(folder)]
    folder_label = folder.name

    async with sem:
        backup_in_progress.inc()
        start = datetime.now(timezone.utc)

        print(f"[{start.isoformat()}] START folder={folder_label} path={folder}")

        with backup_run_duration_seconds.labels(folder=folder_label).time():
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()

        end = datetime.now(timezone.utc)
        rc = proc.returncode

        prefix = f"[{folder_label}] "

        # Parse stdout for METRIC lines; hide those from logs by default
        if out:
            for raw in out.decode(errors="replace").splitlines(True):
                line = raw.rstrip("\n")
                ingest_encrypt_metrics(line)
                if not line.startswith("METRIC "):
                    sys.stdout.write(prefix + raw)

        if err:
            for raw in err.decode(errors="replace").splitlines(True):
                sys.stderr.write(prefix + raw)

        if rc == 0:
            backup_runs_total.labels(folder=folder_label, result="success").inc()
            status = "OK"
        else:
            backup_runs_total.labels(folder=folder_label, result="failure").inc()
            backup_upload_failures_total.labels(folder=folder_label).inc()
            status = "FAIL"
            # Stage is unknown here (encrypt.py is a subprocess). Stage-level errors should be
            # emitted by encrypt.py if you choose to add them later.
            observe_error(folder_label, "upload")

        print(f"[{end.isoformat()}] END   folder={folder_label} status={status} rc={rc}")

        backup_in_progress.dec()
        return rc


async def run_batch(folders: List[Path]) -> int:
    """Runs a batch of backups for a list of folders."""
    max_conc = env_int("BACKUP_MAX_CONCURRENCY", 4)
    sem = asyncio.Semaphore(max(1, max_conc))

    batch_start = datetime.now(timezone.utc)
    results = await asyncio.gather(*[asyncio.create_task(run_one(folder, sem)) for folder in folders])
    batch_end = datetime.now(timezone.utc)

    duration = (batch_end - batch_start).total_seconds()
    backup_last_batch_duration_seconds.set(duration)

    ok = all(rc == 0 for rc in results)
    backup_last_batch_success.set(1 if ok else 0)

    if ok:
        HEALTH_FILE.write_text(datetime.now(timezone.utc).isoformat())
        backup_last_success_timestamp.set(datetime.now(timezone.utc).timestamp())

    return 0 if ok else 1


# ----------------------------
# Main
# ----------------------------
async def main_async() -> int:
    """The main asynchronous entry point of the runner."""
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

    run_on_startup = env_bool("BACKUP_RUN_ON_STARTUP", True)

    # --- Retention config ---
    retention_days = env_int("BACKUP_RETENTION_DAYS", 0)
    suffix = env("BACKUP_KEY_SUFFIX", ".zip.enc") or ".zip.enc"
    bucket = env("S3_BUCKET")

    s3 = None
    base_prefix = (env("S3_PREFIX", "") or "").strip("/")

    if retention_days > 0:
        if not bucket:
            print("BACKUP_RETENTION_DAYS set but S3_BUCKET is missing", file=sys.stderr)
            return 2
        s3 = make_s3_client()

    def folder_prefix(name: str) -> str:
        return f"{base_prefix}/{name}/" if base_prefix else f"{name}/"

    async def run_and_cleanup(label: str) -> None:
        rc = await run_batch(folders)
        if rc != 0:
            print(f"One or more backups failed in the {label} batch.", file=sys.stderr)
            return

        # Retention runs only after a successful batch.
        if retention_days > 0 and s3:
            backup_retention_last_run_timestamp.set(datetime.now(timezone.utc).timestamp())

            try:
                deleted_total = 0
                for f in folders:
                    deleted = apply_retention_for_prefix(
                        s3,
                        bucket=bucket,
                        prefix=folder_prefix(f.name),
                        retention_days=retention_days,
                        suffix=suffix,
                    )
                    deleted_total += deleted
                    if deleted:
                        backup_retention_deleted_objects_total.labels(folder=f.name).inc(deleted)

                print(f"Retention: deleted {deleted_total} object(s) older than {retention_days} days.")
            except Exception:
                backup_retention_errors_total.inc()
                observe_error("global", "retention")
                raise

    if run_on_startup:
        print("Running initial backup batch on startup...")
        await run_and_cleanup("startup")
    else:
        print("Skipping startup backup batch (BACKUP_RUN_ON_STARTUP=false).")

    if mode_interval:
        interval = env_int("BACKUP_INTERVAL_SECONDS", 3600)
        if interval < 10:
            print("BACKUP_INTERVAL_SECONDS must be >= 10", file=sys.stderr)
            return 2

        while True:
            await asyncio.sleep(interval)
            await run_and_cleanup("interval")

    # Daily UTC mode
    h, m = parse_hhmm(mode_daily)
    while True:
        secs = seconds_until_next_daily_utc(h, m)
        print(f"Sleeping until next daily run (UTC {h:02d}:{m:02d}) in {int(secs)}s")
        await asyncio.sleep(secs)
        await run_and_cleanup("daily")


def main() -> int:
    """The synchronous entry point that runs the asyncio loop."""
    try:
        return asyncio.run(main_async())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
