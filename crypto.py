import os
from pathlib import Path

from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.ciphers import algorithms, Cipher, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"ZENC2"  # new format (streaming)
SALT_LEN = 16
IV_LEN = 16  # AES-CTR IV length
ENC_KEY_LEN = 32  # AES-256
MAC_KEY_LEN = 32  # HMAC-SHA256 key
KDF_LEN = ENC_KEY_LEN + MAC_KEY_LEN

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def _derive_keys(password: str, salt: bytes) -> tuple[bytes, bytes]:
    kdf = Scrypt(
        salt=salt,
        length=KDF_LEN,
        n=2**14,
        r=8,
        p=1,
    )
    key_material = kdf.derive(password.encode("utf-8"))
    return key_material[:ENC_KEY_LEN], key_material[ENC_KEY_LEN:]


def encrypt_file(password: str, in_path: Path, out_path: Path) -> None:
    """
    Streaming encryption:
      Output format:
        MAGIC(5) || salt(16) || iv(16) || ciphertext(...) || hmac(32)

    Cipher: AES-256-CTR
    Integrity: HMAC-SHA256 over (MAGIC || salt || iv || ciphertext)
    """
    salt = os.urandom(SALT_LEN)
    iv = os.urandom(IV_LEN)
    enc_key, mac_key = _derive_keys(password, salt)

    cipher = Cipher(algorithms.AES(enc_key), modes.CTR(iv))
    encryptor = cipher.encryptor()

    h = hmac.HMAC(mac_key, hashes.SHA256())
    header = MAGIC + salt + iv
    h.update(header)

    with in_path.open("rb") as fin, out_path.open("wb") as fout:
        fout.write(header)

        while True:
            chunk = fin.read(CHUNK_SIZE)
            if not chunk:
                break
            c = encryptor.update(chunk)
            h.update(c)
            fout.write(c)

        final = encryptor.finalize()
        if final:
            h.update(final)
            fout.write(final)

        tag = h.finalize()
        fout.write(tag)


def decrypt_file(password: str, in_path: Path, out_path: Path) -> None:
    """
    Streaming decryption with integrity verification.

    Does not load into memory; decrypts to a temp file, verifies HMAC,
    then atomically replaces the output file.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix(out_path.suffix + ".tmp")

    # Ensure we don't accidentally keep an old tmp from a previous crash
    if tmp_out.exists():
        tmp_out.unlink()

    try:
        with in_path.open("rb") as fin:
            header_len = len(MAGIC) + SALT_LEN + IV_LEN
            header = fin.read(header_len)
            if len(header) != header_len:
                raise ValueError("Encrypted file too short (missing header).")
            if not header.startswith(MAGIC):
                raise ValueError("Not a valid encrypted file (bad magic).")

            salt = header[len(MAGIC) : len(MAGIC) + SALT_LEN]
            iv = header[len(MAGIC) + SALT_LEN : header_len]
            enc_key, mac_key = _derive_keys(password, salt)

            tag_len = hashes.SHA256().digest_size  # 32
            fin.seek(0, os.SEEK_END)
            total_size = fin.tell()

            min_size = header_len + tag_len
            if total_size < min_size:
                raise ValueError("Encrypted file too short.")

            ciphertext_size = total_size - (header_len + tag_len)

            h = hmac.HMAC(mac_key, hashes.SHA256())
            h.update(header)

            fin.seek(header_len)

            cipher = Cipher(algorithms.AES(enc_key), modes.CTR(iv))
            decryptor = cipher.decryptor()

            remaining = ciphertext_size

            with tmp_out.open("wb") as fout:
                while remaining > 0:
                    to_read = CHUNK_SIZE if remaining >= CHUNK_SIZE else remaining
                    c = fin.read(to_read)
                    if len(c) != to_read:
                        raise ValueError("Unexpected EOF while reading ciphertext.")
                    remaining -= to_read

                    h.update(c)
                    p = decryptor.update(c)
                    if p:
                        fout.write(p)

                final = decryptor.finalize()
                if final:
                    fout.write(final)

                stored_tag = fin.read(tag_len)
                if len(stored_tag) != tag_len:
                    raise ValueError("Missing authentication tag.")

            # Verify integrity (raises on failure)
            h.verify(stored_tag)

        # Success: atomically move tmp to destination
        tmp_out.replace(out_path)

    except Exception:
        # Best-effort cleanup
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
        raise
