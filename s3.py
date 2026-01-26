from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

from env import env, env_bool, env_int


def make_s3_client() -> "boto3.client":
    endpoint_url = env("S3_ENDPOINT_URL")
    region = env("S3_REGION", "eu-west-3")
    path_style = env_bool("S3_PATH_STYLE", False)
    verify_ssl = env_bool("S3_VERIFY_SSL", True)

    access_key = env("S3_ACCESS_KEY") or env("AWS_ACCESS_KEY_ID")
    secret_key = env("S3_SECRET_KEY") or env("AWS_SECRET_ACCESS_KEY")
    session_token = env("S3_SESSION_TOKEN") or env("AWS_SESSION_TOKEN")

    if not endpoint_url:
        raise SystemExit("Missing env var: S3_ENDPOINT_URL")

    if not access_key or not secret_key:
        raise SystemExit("Missing env vars: S3_ACCESS_KEY and S3_SECRET_KEY")

    s3_config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path" if path_style else "auto"},
    )

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        aws_session_token=session_token,
        verify=verify_ssl,
        config=s3_config,
    )


def _transfer_config() -> TransferConfig:
    chunk_mb = env_int("S3_MULTIPART_CHUNK_MB", 8)
    max_conc = env_int("S3_MAX_CONCURRENCY", 8)
    chunk_bytes = max(5 * 1024 * 1024, chunk_mb * 1024 * 1024)  # S3 min part size is 5MB

    return TransferConfig(
        multipart_threshold=chunk_bytes,
        multipart_chunksize=chunk_bytes,
        max_concurrency=max_conc,
        use_threads=True,
    )


def upload_to_s3(client, file_path: Path, bucket: str, key: str, extra_args: dict) -> None:
    client.upload_file(
        Filename=str(file_path),
        Bucket=bucket,
        Key=key,
        ExtraArgs=extra_args,
        Config=_transfer_config(),
    )


def download_from_s3(client, bucket: str, key: str, out_path: Path) -> None:
    """
    Stream-download to disk (does not load the whole object into RAM).
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    client.download_file(
        Bucket=bucket,
        Key=key,
        Filename=str(out_path),
        Config=_transfer_config(),
    )


def build_object_key(folder: Path) -> str:
    """
    Folder name is the key prefix; file name is UTC datetime.

    If S3_PREFIX is set, keys look like:
      S3_PREFIX/<folder>/<timestamp>.zip.enc
    Else:
      <folder>/<timestamp>.zip.enc
    """
    folder_name = folder.name

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    suffix = env("BACKUP_KEY_SUFFIX", ".zip.enc") or ".zip.enc"

    base_prefix = (env("S3_PREFIX", "") or "").strip("/")
    if base_prefix:
        return f"{base_prefix}/{folder_name}/{ts}{suffix}"

    return f"{folder_name}/{ts}{suffix}"


_TS_FMT = "%Y-%m-%dT%H-%M-%SZ"


def iter_object_keys(client, bucket: str, prefix: str) -> Iterable[str]:
    token = None
    while True:
        kwargs = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token

        resp = client.list_objects_v2(**kwargs)
        for obj in resp.get("Contents", []):
            yield obj["Key"]

        if resp.get("IsTruncated"):
            token = resp.get("NextContinuationToken")
        else:
            break


def delete_keys(client, bucket: str, keys: list[str]) -> None:
    if not keys:
        return

    for i in range(0, len(keys), 1000):
        batch = keys[i : i + 1000]
        client.delete_objects(
            Bucket=bucket,
            Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
        )


def _parse_ts_from_key(key: str, suffix: str) -> datetime | None:
    """
    Extract UTC timestamp from a key like:
      <prefix>/<folder>/<YYYY-MM-DDTHH-MM-SSZ><suffix>
    Returns None if format doesn't match.
    """
    filename = key.rsplit("/", 1)[-1]
    if not filename.endswith(suffix):
        return None

    ts_str = filename[: -len(suffix)]
    try:
        return datetime.strptime(ts_str, _TS_FMT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def apply_retention_for_prefix(
    client,
    bucket: str,
    prefix: str,
    retention_days: int,
    suffix: str = ".zip.enc",
    now: datetime | None = None,
) -> int:
    """
    Delete objects older than retention_days under a prefix.

    Streaming implementation:
      - iterates keys under the prefix
      - buffers deletions up to delete_batch_size
      - calls DeleteObjects in batches (max 1000 per S3 API)

    Only deletes keys whose filename matches the timestamp format + suffix.
    Returns number of deleted objects.
    """
    delete_batch_size = env_int("S3_DELETE_BATCH_SIZE", 1000)
    if retention_days <= 0:
        return 0

    if delete_batch_size < 1:
        delete_batch_size = 1
    if delete_batch_size > 1000:
        delete_batch_size = 1000

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=retention_days)

    deleted_count = 0
    batch: list[str] = []

    for key in iter_object_keys(client, bucket, prefix):
        ts = _parse_ts_from_key(key, suffix=suffix)
        if ts is None or ts >= cutoff:
            continue

        batch.append(key)

        if len(batch) >= delete_batch_size:
            delete_keys(client, bucket, batch)
            deleted_count += len(batch)
            batch.clear()

    # Flush last partial batch
    if batch:
        delete_keys(client, bucket, batch)
        deleted_count += len(batch)

    return deleted_count
