import os
from pathlib import Path
import sys
import tempfile
import zipfile

from crypto import encrypt_file
from env import env
from s3 import build_object_key, make_s3_client, upload_to_s3


def zip_folder(src_dir: Path, zip_path: Path) -> None:
    """Zips a folder into a ZIP file.

    The root folder name is preserved inside the ZIP.

    Args:
        src_dir: The Path to the source directory to zip.
        zip_path: The Path to the destination ZIP file.
    """
    src_dir = src_dir.resolve()
    with zipfile.ZipFile(
        zip_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as zf:
        for root, _, files in os.walk(src_dir):
            root_path = Path(root)
            for name in files:
                file_path = root_path / name
                # Keep the folder name at top-level inside the zip
                arcname = file_path.relative_to(src_dir.parent)
                zf.write(file_path, arcname.as_posix())


def main() -> int:
    """The main entry point for the encryption and upload script.

    Expects a folder path as a command-line argument.
    Zips the folder, encrypts the ZIP file, and uploads it to S3.

    Returns:
        0 on success, 2 on invalid arguments or missing configuration.
    """
    if len(sys.argv) != 2:
        print(f"Usage: {Path(sys.argv[0]).name} <folder_path>", file=sys.stderr)
        return 2

    folder = Path(sys.argv[1]).expanduser()
    if not folder.exists() or not folder.is_dir():
        print(f"Error: '{folder}' is not a folder.", file=sys.stderr)
        return 2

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
    storage_class = env("S3_STORAGE_CLASS")  # optional

    extra_args = {"ContentType": content_type}
    if storage_class:
        extra_args["StorageClass"] = storage_class

    work_dir = Path(env("BACKUP_WORK_DIR", "/tmp")).expanduser()
    work_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=str(work_dir)) as td:
        td_path = Path(td)

        # key looks like "<folder>/<timestamp>.zip.enc" or "prefix/<folder>/<timestamp>.zip.enc"
        object_name = Path(key).name  # "<timestamp>.zip.enc"

        tmp_enc = td_path / object_name
        # .enc removed -> "<timestamp>.zip"
        tmp_zip = td_path / object_name.replace(".enc", "")

        print(f"Zipping: {folder} -> {tmp_zip}")
        zip_folder(folder, tmp_zip)

        print(f"Encrypting -> {tmp_enc}")
        encrypt_file(password, tmp_zip, tmp_enc)

        size = tmp_enc.stat().st_size
        print(f"Uploading {size} bytes to s3://{bucket}/{key}")
        upload_to_s3(s3, tmp_enc, bucket, key, extra_args)

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
