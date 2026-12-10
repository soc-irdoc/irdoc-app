"""Encryption of stored third-party credentials with a key derived from SECRET_KEY."""
import base64

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings


def _fernet(label: bytes) -> Fernet:
    """HKDF makes the key uniformly distributed whatever SECRET_KEY looks like,
    and the label keeps the keys for different purposes apart."""
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label).derive(
        settings.SECRET_KEY.encode()
    )
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt(secret: str, label: bytes) -> str:
    return _fernet(label).encrypt(secret.encode()).decode()


def decrypt(encrypted: str, label: bytes) -> str:
    return _fernet(label).decrypt(encrypted.encode()).decode()
