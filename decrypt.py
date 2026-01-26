import argparse
from pathlib import Path
import sys
import tempfile

from crypto import decrypt_file
from env import env
from s3 import download_from_s3, make_s3_client


def parse_args():
    p = argparse.ArgumentParser(description="Download and decrypt an encrypted ZIP from S3-compatible storage.")
    p.add_argument("key", help="S3 object key to download (e.g. backups/photos/20260125T120000Z.zip.enc)")
    p.add_argument("--out", default=None, help="Output path for decrypted ZIP (default: ./decrypted.zip)")
    return p.parse_args()


def main() -> int:
    args = parse_args()

    bucket = env("S3_BUCKET")
    if not bucket:
        print("Missing env var: S3_BUCKET", file=sys.stderr)
        return 2

    password = env("BACKUP_PASSWORD")
    if not password:
        print("Missing env var: BACKUP_PASSWORD", file=sys.stderr)
        return 2

    out_path = Path(args.out).expanduser() if args.out else Path("decrypted.zip")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    work_dir = Path(env("BACKUP_WORK_DIR", "/tmp")).expanduser()
    work_dir.mkdir(parents=True, exist_ok=True)

    s3 = make_s3_client()

    with tempfile.TemporaryDirectory(dir=str(work_dir)) as td:
        td_path = Path(td)
        enc_path = td_path / "downloaded.zip.enc"

        print(f"Downloading s3://{bucket}/{args.key} -> {enc_path}")
        download_from_s3(s3, bucket, args.key, enc_path)
        print(f"Downloaded {enc_path.stat().st_size} bytes")

        try:
            print(f"Decrypting -> {out_path}")
            decrypt_file(password, enc_path, out_path)
        except Exception as e:
            print(f"Decryption failed: {e}", file=sys.stderr)
            return 1

    print(f"Wrote decrypted ZIP: {out_path}")
    print("Unzip it with your normal unzip tool.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
