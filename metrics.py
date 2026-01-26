from prometheus_client import Counter, Gauge, Histogram

# ----------------------------
# Labels
# ----------------------------
# Keep label sets small to avoid high-cardinality metrics.
STAGES = ("zip", "encrypt", "upload", "retention")

# ----------------------------
# Core metrics (correctness / health)
# ----------------------------
backup_runs_total = Counter(
    "backup_runs_total",
    "Number of backup runs by folder and result",
    ["folder", "result"],  # result: success|failure
)

backup_last_batch_success = Gauge(
    "backup_last_batch_success",
    "Whether the last batch succeeded (1) or failed (0)",
)

backup_last_success_timestamp = Gauge(
    "backup_last_success_timestamp",
    "Unix timestamp of the last successful batch",
)

backup_last_batch_duration_seconds = Gauge(
    "backup_last_batch_duration_seconds",
    "Duration of the last completed batch (seconds)",
)

backup_discovered_folders = Gauge(
    "backup_discovered_folders",
    "Number of discovered folders under BACKUP_DATA_ROOT",
)

# ----------------------------
# Performance metrics
# ----------------------------
backup_run_duration_seconds = Histogram(
    "backup_run_duration_seconds",
    "Duration of a backup run per folder (seconds)",
    ["folder"],
    # Buckets tuned for backup jobs (seconds)
    buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, float("inf")),
)

backup_in_progress = Gauge(
    "backup_in_progress",
    "Number of backup runs currently in progress",
)

# ----------------------------
# Retention metrics
# ----------------------------
backup_retention_deleted_objects_total = Counter(
    "backup_retention_deleted_objects_total",
    "Number of backup objects deleted by retention policy",
    ["folder"],
)

backup_retention_last_run_timestamp = Gauge(
    "backup_retention_last_run_timestamp",
    "Unix timestamp of the last retention pass",
)

backup_retention_errors_total = Counter(
    "backup_retention_errors_total",
    "Number of retention errors (list/delete failures, permission errors, etc.)",
)

# ----------------------------
# S3 upload metrics
# ----------------------------
backup_upload_bytes_total = Counter(
    "backup_upload_bytes_total",
    "Total bytes uploaded to object storage for backups",
    ["folder"],
)

backup_upload_duration_seconds = Histogram(
    "backup_upload_duration_seconds",
    "Upload duration to object storage (seconds)",
    ["folder"],
    buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600, float("inf")),
)

backup_upload_failures_total = Counter(
    "backup_upload_failures_total",
    "Number of upload failures to object storage",
    ["folder"],
)

# ----------------------------
# Advanced / optional metrics
# ----------------------------
backup_compression_ratio = Gauge(
    "backup_compression_ratio",
    "Compression ratio for a folder (zip_bytes / source_bytes). Lower is better.",
    ["folder"],
)

backup_source_bytes_total = Counter(
    "backup_source_bytes_total",
    "Total source bytes observed/processed for backups (before compression)",
    ["folder"],
)

backup_errors_total = Counter(
    "backup_errors_total",
    "Number of errors by folder and stage",
    ["folder", "stage"],  # stage in {zip, encrypt, upload, retention}
)


# ----------------------------
# Convenience helpers (optional)
# ----------------------------
def observe_error(folder: str, stage: str) -> None:
    """
    Record an error at a specific stage for a folder.
    """
    if stage not in STAGES:
        # avoid unexpected cardinality from arbitrary strings
        stage = "retention"  # safest default stage bucket
    backup_errors_total.labels(folder=folder, stage=stage).inc()


def observe_upload(folder: str, bytes_uploaded: int) -> None:
    """
    Record uploaded bytes for a folder (call after a successful upload).
    """
    if bytes_uploaded > 0:
        backup_upload_bytes_total.labels(folder=folder).inc(bytes_uploaded)
