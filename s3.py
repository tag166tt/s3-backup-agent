from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

from env import env, env_bool, env_int


def make_s3_client() -> "boto3.client":
    endpoint_url = env("S3_ENDPOINT_URL")
    region = env("S3_REGION", "eu-west-3")
    path_style = env_bool("S3_PATH_STYLE", False)
    verify_ssl = env_bool("S3_VERIFY_SSL", True)

    access_key = env("AWS_ACCESS_KEY_ID")
    secret_key = env("AWS_SECRET_ACCESS_KEY")
    session_token = env("AWS_SESSION_TOKEN")  # optional

    if not endpoint_url:
        raise SystemExit("Missing env var: S3_ENDPOINT_URL")

    if not access_key or not secret_key:
        raise SystemExit("Missing env vars: AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY")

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

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = env("BACKUP_KEY_SUFFIX", ".zip.enc") or ".zip.enc"

    base_prefix = (env("S3_PREFIX", "") or "").strip("/")
    if base_prefix:
        return f"{base_prefix}/{folder_name}/{ts}{suffix}"

    return f"{folder_name}/{ts}{suffix}"
