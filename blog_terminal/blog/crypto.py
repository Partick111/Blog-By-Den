"""用户敏感配置的对称加密（Fernet）

- 密文格式：enc:v1:<Fernet token>，前缀用于识别加密值并兼容存量明文；
- 密钥来自 settings.AI_CONFIG_ENCRYPTION_KEY（生产启动校验必填，本地开发也需配置后才能存取 API Key）；
- 解密失败（密钥更换 / 密文损坏）抛 SecretCryptoError，由调用方转成可读提示，避免阻塞其他请求。
"""

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

ENCRYPTED_PREFIX = "enc:v1:"


class SecretCryptoError(ValueError):
    """加解密失败（密钥未配置 / 格式非法 / 密文无法解开）"""


def _fernet() -> Fernet:
    key = (settings.AI_CONFIG_ENCRYPTION_KEY or "").strip()
    if not key:
        raise SecretCryptoError("未配置 AI_CONFIG_ENCRYPTION_KEY，无法加解密 API Key")
    try:
        return Fernet(key.encode())
    except Exception as e:  # noqa: BLE001
        raise SecretCryptoError(
            "AI_CONFIG_ENCRYPTION_KEY 格式无效，需为 Fernet 生成的密钥"
        ) from e


def is_encrypted(stored: str) -> bool:
    return bool(stored) and stored.startswith(ENCRYPTED_PREFIX)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    f = _fernet()
    return ENCRYPTED_PREFIX + f.encrypt(plain.encode()).decode()


def decrypt_secret(stored: str) -> str:
    if not stored:
        return ""
    if not stored.startswith(ENCRYPTED_PREFIX):
        return stored  # 兼容存量明文（0011 数据迁移后库中不应存在）
    f = _fernet()
    try:
        return f.decrypt(stored[len(ENCRYPTED_PREFIX) :].encode()).decode()
    except InvalidToken as e:
        raise SecretCryptoError("API Key 解密失败：请到 AI 设置中重新保存") from e
