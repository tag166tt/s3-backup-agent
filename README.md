# s3-backup-agent

![Python](https://img.shields.io/badge/python-3.12-blue.svg)
![uv](https://img.shields.io/badge/deps-uv-purple)
![flake8](https://github.com/tag166tt/s3-backup-agent/actions/workflows/flake8.yml/badge.svg)
[![Black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![isort](https://img.shields.io/badge/imports-isort-1674b1.svg)](https://pycqa.github.io/isort/)

![Docker](https://img.shields.io/badge/docker-ready-blue)
![GHCR](https://img.shields.io/badge/container-GHCR-blue)

![License](https://img.shields.io/github/license/tag166tt/s3-backup-agent)

`s3-backup-agent` is a lightweight, Docker-first service that performs **encrypted, scheduled backups of folders to
S3-compatible object storage**.

It is designed to run continuously as a container, automatically backing up mounted folders, exposing health status and
Prometheus metrics, and requiring minimal configuration.

---

## Table of Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Configuration](#configuration)
    - [Required environment variables](#required-environment-variables)
    - [Scheduling](#scheduling)
    - [Folder discovery & startup behavior](#folder-discovery--startup-behavior)
    - [S3 object naming](#s3-object-naming)
    - [Healthcheck](#healthcheck)
- [Prometheus metrics](#prometheus-metrics)
- [Volumes](#volumes)
- [Development](#development)
- [Security notes](#security-notes)
- [Why this exists](#why-this-exists)
- [License](#license)

---

## Features

- 🔐 **Strong encryption** (AES-256, password-based)
- ☁️ **S3-compatible storage**
    - AWS S3
    - MinIO
    - Ceph
    - Wasabi
    - Backblaze B2 (S3 API)
    - OVH
    - Any other S3-compatible storage
- 🐳 **Docker-first design**
- ⏱️ **Scheduled execution**
    - Fixed interval
    - Daily at a specific UTC time
- ⚙️ **Concurrent backups** of multiple folders
- ❤️ **Docker healthcheck**
- 📊 **Prometheus metrics**
- 🧱 **Vendor-neutral** (no AWS-specific assumptions)

---

## How it works

1. All folders to back up are mounted as subdirectories under `/data`
2. Each folder is:
    - zipped
    - encrypted
    - uploaded to object storage
3. Objects are stored using this key format:

`<S3_PREFIX>/<folder_name>/<UTC_TIMESTAMP>.zip.enc`

Example:

```txt
backups/photos/20260125T023000Z.zip.enc  
backups/documents/20260125T023000Z.zip.enc
```

> On container startup, `s3-backup-agent` performs an immediate backup run
> by default. This behavior can be disabled by setting
> `BACKUP_RUN_ON_STARTUP=false`.

> If `BACKUP_RETENTION_DAYS` is set, the agent automatically removes
> backups older than the configured number of days from object storage.


---

## Requirements

- Docker (or compatible runtime)
- S3-compatible object storage
- An encryption password

---

## Quick start

### Run with Docker

```bash
docker run --rm \
  -v /host/data:/data:ro \
  -e BACKUP_DAILY_UTC=02:30 \
  -e S3_ENDPOINT_URL=https://minio.example.com \
  -e S3_BUCKET=my-backups \
  -e BACKUP_PASSWORD=super-secret \
  -e S3_ACCESS_KEY=... \
  -e S3_SECRET_KEY=... \
  ghcr.io/tag166tt/s3-backup-agent
```

To disable the initial backup run on container startup:

```bash
-e BACKUP_RUN_ON_STARTUP=false
```

---

## Configuration

### Required environment variables

| Variable          | Description                    |
|-------------------|--------------------------------|
| `S3_ENDPOINT_URL` | S3 endpoint (AWS, MinIO, etc.) |
| `S3_BUCKET`       | Destination bucket             |
| `BACKUP_PASSWORD` | Encryption password            |
| `S3_ACCESS_KEY`   | S3 access key                  |
| `S3_SECRET_KEY`   | S3 secret key                  |

### Scheduling

| Variable                  | Description                |
|---------------------------|----------------------------|
| `BACKUP_INTERVAL_SECONDS` | Run every N seconds        |
| `BACKUP_DAILY_UTC`        | Run daily at `HH:MM` (UTC) |

### Folder discovery & startup behavior

| Variable                    | Default | Description                                               |
|-----------------------------|---------|-----------------------------------------------------------|
| `BACKUP_DATA_ROOT`          | `/data` | Root directory for backups                                |
| `BACKUP_EXCLUDE`            | *(unset)* | Comma-separated folder names to ignore                  |
| `BACKUP_MAX_CONCURRENCY`    | `4`     | Number of folders backed up in parallel                   |
| `BACKUP_JITTER_SECONDS`     | `0`     | Random startup delay (seconds)                            |
| `BACKUP_RUN_ON_STARTUP`     | `true`  | Run a backup batch immediately when the container starts  |

### Work directory

Temporary working files (ZIPs and encrypted archives) are created in `BACKUP_WORK_DIR`. Mount this directory if you want
to control disk usage.

| Variable          | Default | Description                                |
|-------------------|---------|--------------------------------------------|
| `BACKUP_WORK_DIR` | `/tmp`  | Directory used for temporary working files |

### S3 object naming

| Variable            | Default    | Description                                |
|---------------------|------------|--------------------------------------------|
| `S3_PREFIX`         | *(unset)*  | Optional top-level prefix (e.g. `backups`) |
| `BACKUP_KEY_SUFFIX` | `.zip.enc` | Object suffix                              |

### Backup retention

`s3-backup-agent` can automatically delete old backups from the bucket
after a configurable retention period.

Retention is applied **per folder prefix** and only affects objects
whose filenames match the backup timestamp format.

| Variable                  | Default | Description                                         |
|---------------------------|---------|-----------------------------------------------------|
| `BACKUP_RETENTION_DAYS`   | `0`     | Number of days to keep backups (0 = disabled)       |
| `S3_DELETE_BATCH_SIZE`    | `1000`  | Number of keys to delete per S3 API call (1-1000)   |

When enabled, backups older than the configured number of days are deleted
after each successful backup batch.

Example:

```bash
-e BACKUP_RETENTION_DAYS=30
```
This keeps the last 30 days of backups per folder.

### Healthcheck

`s3-backup-agent` writes a heartbeat file after each successful backup batch.

| Variable                      | Default             | Description              |
|-------------------------------|---------------------|--------------------------|
| `HEALTHCHECK_FILE`            | `/tmp/last_success` | Heartbeat file           |
| `HEALTHCHECK_MAX_AGE_SECONDS` | `7200`              | Max age before unhealthy |

---

## Prometheus metrics

Metrics are exposed on `http://<container>:8000/metrics`

### Available metrics

- `backup_runs_total{folder,result}`
- `backup_run_duration_seconds{folder}`
- `backup_in_progress`
- `backup_last_success_timestamp`
- `backup_last_batch_duration_seconds`
- `backup_last_batch_success`
- `backup_discovered_folders`

Change the port with:

```bash
-e METRICS_PORT=9000
```

---

## Volumes

| Path    | Purpose                                          |
|---------|--------------------------------------------------|
| `/data` | Source folders (recommended: read-only)          |
| `/tmp`  | Temporary files (optional mount for performance) |

Example:

```bash
-v /host/data:/data:ro
-v /host/tmp:/tmp
```

---

## Development

### Setup

```bash
make init
```

### Linting

```bash
make lint
```

### Update dependencies

```bash
make lock
make sync
```

---

## Security notes

- Encryption happens before upload
- Object storage never sees plaintext data
- Keep your `BACKUP_PASSWORD` safe — it is required to decrypt backups
- Prefer mounting `/data` as read-only
- Retention cleanup requires `s3:ListBucket` and `s3:DeleteObject` permissions

---

## Why this exists

`s3-backup-agent` is intentionally simple:

- No databases
- No stateful services
- No cloud lock-in
- No complex configuration

**Just encrypted backups, done reliably.**

---

## License

MIT License
