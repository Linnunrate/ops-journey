"""Host credential encryption helpers."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


@lru_cache
def _keys() -> list[str]:
    raw = getattr(settings, "secret_keys", "") or ""
    keys = [part.strip() for part in raw.split(",") if part.strip()]
    if not keys:
        raise RuntimeError("SECRET_KEYS is not set")
    return keys


def encrypt_secret(value: str) -> str:
    fernet = Fernet(_keys()[0].encode())
    return fernet.encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    for key in _keys():
        try:
            return Fernet(key.encode()).decrypt(value.encode()).decode()
        except InvalidToken:
            continue
    raise RuntimeError("secret cannot be decrypted with any SECRET_KEYS")
