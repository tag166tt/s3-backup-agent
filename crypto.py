import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"ZENC1"
SALT_LEN = 16
NONCE_LEN = 12
KEY_LEN = 32  # AES-256


def derive_key(password: str, salt: bytes) -> bytes:
    kdf = Scrypt(
        salt=salt,
        length=KEY_LEN,
        n=2**14,
        r=8,
        p=1,
    )
    return kdf.derive(password.encode("utf-8"))


def encrypt_file(password: str, in_path: Path, out_path: Path) -> None:
    salt = os.urandom(SALT_LEN)
    key = derive_key(password, salt)

    nonce = os.urandom(NONCE_LEN)
    aesgcm = AESGCM(key)

    plaintext = in_path.read_bytes()
    ciphertext = aesgcm.encrypt(nonce, plaintext, associated_data=None)

    # Format: b"ZENC1" + salt + nonce + ciphertext
    out_path.write_bytes(b"ZENC1" + salt + nonce + ciphertext)


def decrypt_bytes(password: str, data: bytes) -> bytes:
    min_len = len(MAGIC) + SALT_LEN + NONCE_LEN + 1
    if len(data) < min_len or data[: len(MAGIC)] != MAGIC:
        raise ValueError("Not a valid encrypted object (missing header/magic).")

    off = len(MAGIC)
    salt = data[off : off + SALT_LEN]
    off += SALT_LEN
    nonce = data[off : off + NONCE_LEN]
    off += NONCE_LEN
    ciphertext = data[off:]

    key = derive_key(password, salt)
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, associated_data=None)
