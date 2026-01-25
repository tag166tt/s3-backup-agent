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

    access_key = env("S3_ACCESS_KEY")
    secret_key = env("S3_SECRET_KEY")
    session_token = env("S3_SESSION_TOKEN")  # optional

    if not endpoint_url:
        raise SystemExit("Missing env var: S3_ENDPOINT_URL")

    if not access_key or not secret_key:
        raise SystemExit("Missing S3 credentials: " "S3_ACCESS_KEY and S3_SECRET_KEY must be set")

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


def upload_to_s3(client, file_path: Path, bucket: str, key: str, extra_args: dict) -> None:
    chunk_mb = env_int("S3_MULTIPART_CHUNK_MB", 8)
    max_conc = env_int("S3_MAX_CONCURRENCY", 8)
    chunk_bytes = max(5 * 1024 * 1024, chunk_mb * 1024 * 1024)  # S3 min part size is 5MB

    transfer_cfg = TransferConfig(
        multipart_threshold=chunk_bytes,
        multipart_chunksize=chunk_bytes,
        max_concurrency=max_conc,
        use_threads=True,
    )

    client.upload_file(
        Filename=str(file_path),
        Bucket=bucket,
        Key=key,
        ExtraArgs=extra_args,
        Config=transfer_cfg,
    )


def download_object_bytes(client, bucket: str, key: str) -> bytes:
    resp = client.get_object(Bucket=bucket, Key=key)
    body = resp["Body"]
    try:
        return body.read()
    finally:
        body.close()


def build_object_key(folder: Path) -> str:
    # Folder name becomes the key "directory"
    folder_name = folder.name

    # Filename is UTC datetime
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = env("BACKUP_KEY_SUFFIX", ".zip.enc") or ".zip.enc"

    # Optional global prefix, e.g. "backups" (no trailing slash needed)
    base_prefix = (env("S3_PREFIX", "") or "").strip("/")
    if base_prefix:
        return f"{base_prefix}/{folder_name}/{ts}{suffix}"

    return f"{folder_name}/{ts}{suffix}"
