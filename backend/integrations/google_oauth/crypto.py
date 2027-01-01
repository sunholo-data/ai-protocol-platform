"""AES-256-GCM encryption for stored Google refresh tokens.

Ciphertext is ``base64(nonce || ciphertext+tag)`` so it fits a Firestore
string field. The owner's uid is bound in as AES-GCM associated data, so a
grant copied or misfiled under another uid fails to decrypt rather than
handing that user someone else's Drive. The key comes from ``GOOGLE_TOKEN_ENC_KEY`` (Secret Manager);
without it stored grants are inert, which is the documented rollback path.
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from integrations.google_oauth.config import token_enc_key

_NONCE_BYTES = 12


class DecryptionError(ValueError):
    """Stored ciphertext could not be decrypted (wrong key, corrupt, or tampered)."""


def encrypt(plaintext: str, *, uid: str) -> str:
    nonce = os.urandom(_NONCE_BYTES)
    sealed = AESGCM(token_enc_key()).encrypt(nonce, plaintext.encode("utf-8"), uid.encode("utf-8"))
    return base64.b64encode(nonce + sealed).decode("ascii")


def decrypt(ciphertext: str, *, uid: str) -> str:
    key = token_enc_key()
    try:
        blob = base64.b64decode(ciphertext, validate=True)
        plaintext = AESGCM(key).decrypt(blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], uid.encode("utf-8"))
    except (InvalidTag, binascii.Error, ValueError) as exc:
        raise DecryptionError("stored Google token could not be decrypted") from exc
    return plaintext.decode("utf-8")
