import argparse
from pathlib import Path
import sys

from crypto import decrypt_bytes
from env import env
from s3 import download_object_bytes, make_s3_client


def parse_args():
    """Parses command-line arguments for the decryption script.

    Returns:
        The parsed argparse.Namespace object.
    """
    p = argparse.ArgumentParser(description="Download and decrypt an encrypted ZIP from S3-compatible storage.")
    p.add_argument("key", help="S3 object key to download (e.g. backups/20260125T120000Z-folder.zip.enc)")
    p.add_argument("--out", default=None, help="Output path for decrypted ZIP (default: ./decrypted.zip)")
    return p.parse_args()


def main() -> int:
    """The main entry point for the decryption script.

    Downloads an encrypted object from S3, decrypts it using the provided
    password, and saves the result as a ZIP file.

    Returns:
        0 on success, non-zero on failure.
    """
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

    s3 = make_s3_client()

    print(f"Downloading s3://{bucket}/{args.key}")
    enc = download_object_bytes(s3, bucket, args.key)
    print(f"Downloaded {len(enc)} bytes")

    try:
        plaintext_zip = decrypt_bytes(password, enc)
    except Exception as e:
        print(f"Decryption failed: {e}", file=sys.stderr)
        return 1

    out_path.write_bytes(plaintext_zip)
    print(f"Wrote decrypted ZIP: {out_path}")
    print("Unzip it with your normal unzip tool.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
