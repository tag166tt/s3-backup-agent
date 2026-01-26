import json
import os
from pathlib import Path
import sys
import tempfile
import time
import zipfile

from crypto import encrypt_file
from env import env
from s3 import build_object_key, make_s3_client, upload_to_s3


def emit_metric(name: str, value, **labels) -> None:
    """
    Emit a single JSON metric line to stdout.
    runner.py will parse lines starting with "METRIC " (stable prefix).
    """
    payload = {"name": name, "value": value, "labels": labels}
    print("METRIC " + json.dumps(payload, separators=(",", ":")))


def zip_folder(src_dir: Path, zip_path: Path) -> int:
    """Zips a folder into a ZIP file and returns total source bytes zipped."""
    src_dir = src_dir.resolve()
    total_bytes = 0

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for root, _, files in os.walk(src_dir):
            root_path = Path(root)
            for name in files:
                file_path = root_path / name
                try:
                    total_bytes += file_path.stat().st_size
                except OSError:
                    pass
                arcname = file_path.relative_to(src_dir.parent)
                zf.write(file_path, arcname.as_posix())

    return total_bytes


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {Path(sys.argv[0]).name} <folder_path>", file=sys.stderr)
        return 2

    folder = Path(sys.argv[1]).expanduser()
    if not folder.exists() or not folder.is_dir():
        print(f"Error: '{folder}' is not a folder.", file=sys.stderr)
        return 2

    folder_label = folder.name

    bucket = env("S3_BUCKET")
    if not bucket:
        print("Missing env var: S3_BUCKET", file=sys.stderr)
        return 2

    password = env("BACKUP_PASSWORD")
    if not password:
        print("Missing env var: BACKUP_PASSWORD", file=sys.stderr)
        return 2

    s3 = make_s3_client()
    key = build_object_key(folder)

    content_type = env("S3_CONTENT_TYPE", "application/octet-stream")
    storage_class = env("S3_STORAGE_CLASS")
    extra_args = {"ContentType": content_type}
    if storage_class:
        extra_args["StorageClass"] = storage_class

    work_dir = Path(env("BACKUP_WORK_DIR", "/tmp")).expanduser()
    work_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=str(work_dir)) as td:
        td_path = Path(td)

        object_name = Path(key).name  # "<timestamp>.zip.enc"
        tmp_enc = td_path / object_name
        tmp_zip = td_path / object_name.replace(".enc", "")  # "<timestamp>.zip"

        # ZIP
        t0 = time.monotonic()
        print(f"Zipping: {folder} -> {tmp_zip}")
        source_bytes = zip_folder(folder, tmp_zip)
        zip_seconds = time.monotonic() - t0

        zip_bytes = tmp_zip.stat().st_size
        emit_metric("backup_source_bytes", source_bytes, folder=folder_label)
        emit_metric("backup_zip_bytes", zip_bytes, folder=folder_label)
        emit_metric("backup_zip_duration_seconds", zip_seconds, folder=folder_label)
        if source_bytes > 0:
            emit_metric("backup_compression_ratio", zip_bytes / source_bytes, folder=folder_label)

        # ENCRYPT
        t1 = time.monotonic()
        print(f"Encrypting -> {tmp_enc}")
        encrypt_file(password, tmp_zip, tmp_enc)
        enc_seconds = time.monotonic() - t1

        enc_bytes = tmp_enc.stat().st_size
        emit_metric("backup_encrypt_bytes", enc_bytes, folder=folder_label)
        emit_metric("backup_encrypt_duration_seconds", enc_seconds, folder=folder_label)

        # UPLOAD
        t2 = time.monotonic()
        print(f"Uploading {enc_bytes} bytes to s3://{bucket}/{key}")
        upload_to_s3(s3, tmp_enc, bucket, key, extra_args)
        upload_seconds = time.monotonic() - t2

        emit_metric("backup_upload_bytes", enc_bytes, folder=folder_label)
        emit_metric("backup_upload_duration_seconds", upload_seconds, folder=folder_label)

        # Helpful info line (not parsed)
        print(f"Uploaded key: {key}")

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
