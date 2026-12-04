"""Disk and system keyring storage for the account document."""

import base64
import json
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import keyring
from Crypto.Cipher import AES
from keyring.errors import NoKeyringError

LEGACY_KEYRING_SERVICE = "XJTUToolBox"
LEGACY_ACCOUNT_NAME = "accounts"
# WinVault can rewrite the old credential when adding another username to its service.
ACCOUNT_FILE_KEY_SERVICE = "XJTUToolBox/account-file"
ACCOUNT_FILE_KEY_NAME = "account-file-key"
_KEY_SERVICES = (ACCOUNT_FILE_KEY_SERVICE, "XJTUToolBox/account-file-alternate")
ACCOUNT_FILE_FORMAT = "xjtutoolbox-accounts-aes-gcm"
ACCOUNT_FILE_VERSION = 1
_AAD = f"{ACCOUNT_FILE_FORMAT}:{ACCOUNT_FILE_VERSION}".encode("ascii")
_NONCE_SIZE = 12
_TAG_SIZE = 16
_KEY_SIZE = 32


class AccountStorageError(Exception):
    """An account store could not be read or changed safely."""


class AccountFileKeyMissing(AccountStorageError):
    """A protected account file exists, but its keyring entry is missing."""

    def __init__(self, slot: int) -> None:
        super().__init__("系统密码管理器中缺少账户加密密钥。")
        self.slot = slot


@dataclass(frozen=True)
class StoredAccounts:
    text: str
    source: Literal["local", "protected", "legacy"]
    key_slot: int = 0


@dataclass(frozen=True)
class AccountResetResult:
    backup: Path | None
    warnings: tuple[str, ...] = ()


class AccountStorage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read(self) -> StoredAccounts | None:
        local = self._read_local()
        if local is not None:
            return local
        legacy = self._read_legacy()
        return StoredAccounts(legacy, "legacy") if legacy is not None else None

    def write(self, text: str, *, use_keyring: bool) -> None:
        # Validate an existing file (including its key and tag) before replacing it.
        previous = self._read_local()
        data = text.encode("utf-8")
        if use_keyring:
            protected = previous is not None and previous.source == "protected"
            slot = previous.key_slot if protected else 0
            key = self._file_key(slot, create=not protected)
            data = self._protect(data, key, slot)
        self._install(data)

    def reset(self, *, use_keyring: bool, missing_key_only: bool = False) -> AccountResetResult:
        """Install an empty store before retiring the old key."""
        old_slot = None
        missing_key = False
        try:
            previous = self._read_local()
        except AccountFileKeyMissing as exc:
            old_slot = exc.slot
            missing_key = True
        else:
            if missing_key_only:
                raise AccountStorageError("账户文件已不再缺少密钥，请重启应用后检查账户。")
            if previous is not None and previous.source == "protected":
                old_slot = previous.key_slot

        data = b'{"data": [], "encrypted": false, "current": -1}'
        new_slot = None
        if use_keyring:
            # Save to a different keyring entry while the old file is still active.
            new_slot = 0 if old_slot is None else 1 - old_slot
            data = self._protect(data, self._create_key(new_slot), new_slot)

        backup = None
        try:
            if missing_key:
                backup = self._backup_unreadable()
            self._install(data)
        except AccountStorageError:
            if backup is not None:
                with suppress(OSError):
                    backup.unlink()
            if new_slot is not None:
                with suppress(AccountStorageError):
                    self._retire_key(new_slot)
            raise
        warnings = []
        for slot in range(len(_KEY_SERVICES)):
            if slot != new_slot:
                try:
                    self._retire_key(slot)
                except AccountStorageError as exc:
                    warnings.append(str(exc))
        return AccountResetResult(backup, tuple(dict.fromkeys(warnings)))

    @staticmethod
    def _protect(data: bytes, key: bytes, slot: int) -> bytes:
        nonce = os.urandom(_NONCE_SIZE)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        cipher.update(_slot_aad(slot))
        ciphertext, tag = cipher.encrypt_and_digest(data)
        return json.dumps({
            "format": ACCOUNT_FILE_FORMAT,
            "version": ACCOUNT_FILE_VERSION,
            "key_slot": slot,
            "nonce": _encode(nonce),
            "tag": _encode(tag),
            "ciphertext": _encode(ciphertext),
        }).encode("utf-8")

    def _install(self, data: bytes) -> None:
        try:
            self._replace_file(data)
        except OSError as exc:
            raise AccountStorageError("无法写入本地账户文件，请检查存储空间和目录权限。") from exc

    def remove_legacy(self, *, expected: str | None = None) -> None:
        legacy = self._read_legacy()
        if legacy is None or (expected is not None and legacy != expected):
            return
        try:
            keyring.get_keyring().delete_password(LEGACY_KEYRING_SERVICE, LEGACY_ACCOUNT_NAME)
        except Exception as exc:
            raise AccountStorageError("无法清理系统密码管理器里的旧账户凭据。") from exc

    def _read_local(self) -> StoredAccounts | None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as exc:
            raise AccountStorageError("无法读取本地账户文件。") from exc
        try:
            document = json.loads(text)
            if not isinstance(document, dict):
                raise ValueError
            if "format" not in document:
                return StoredAccounts(text, "local")
            if (document["format"] != ACCOUNT_FILE_FORMAT
                    or type(document["version"]) is not int
                    or document["version"] != ACCOUNT_FILE_VERSION):
                raise ValueError
            nonce, tag, ciphertext = (
                base64.b64decode(document[field], validate=True)
                for field in ("nonce", "tag", "ciphertext")
            )
            if len(nonce) != _NONCE_SIZE or len(tag) != _TAG_SIZE:
                raise ValueError
            slot = document.get("key_slot", 0)
            if type(slot) is not int or not 0 <= slot < len(_KEY_SERVICES):
                raise ValueError
            cipher = AES.new(self._file_key(slot), AES.MODE_GCM, nonce=nonce)
            cipher.update(_slot_aad(slot))
            return StoredAccounts(cipher.decrypt_and_verify(ciphertext, tag).decode("utf-8"), "protected", slot)
        except (ValueError, KeyError, TypeError) as exc:
            raise AccountStorageError("本地账户文件格式无效或无法通过完整性验证。") from exc

    @staticmethod
    def _read_legacy() -> str | None:
        # Use the backend directly: the Linux compatibility wrapper suppresses failures.
        try:
            return keyring.get_keyring().get_password(LEGACY_KEYRING_SERVICE, LEGACY_ACCOUNT_NAME)
        except NoKeyringError:
            return None
        except Exception as exc:
            raise AccountStorageError("无法读取系统密码管理器里的旧账户凭据，请检查访问权限。") from exc

    @staticmethod
    def _file_key(slot: int, *, create: bool = False) -> bytes:
        try:
            encoded = keyring.get_keyring().get_password(_KEY_SERVICES[slot], ACCOUNT_FILE_KEY_NAME)
        except Exception as exc:
            raise AccountStorageError("无法访问系统密码管理器中的账户加密密钥，请检查访问权限。") from exc
        if encoded is None:
            if create:
                return AccountStorage._create_key(slot)
            raise AccountFileKeyMissing(slot)
        try:
            key = base64.b64decode(encoded, validate=True)
            if len(key) != _KEY_SIZE:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise AccountStorageError("系统密码管理器中的账户加密密钥无效。") from exc
        return key

    @staticmethod
    def _create_key(slot: int) -> bytes:
        key = os.urandom(_KEY_SIZE)
        encoded = _encode(key)
        service = _KEY_SERVICES[slot]
        try:
            backend = keyring.get_keyring()
            backend.set_password(service, ACCOUNT_FILE_KEY_NAME, encoded)
            saved = backend.get_password(service, ACCOUNT_FILE_KEY_NAME)
        except Exception as exc:
            raise AccountStorageError("无法写入系统密码管理器中的账户加密密钥，请检查访问权限。") from exc
        if saved != encoded:
            raise AccountStorageError("系统密码管理器未能保存账户加密密钥。")
        return key

    @staticmethod
    def _retire_key(slot: int) -> None:
        service = _KEY_SERVICES[slot]
        try:
            backend = keyring.get_keyring()
            if backend.get_password(service, ACCOUNT_FILE_KEY_NAME) is not None:
                backend.delete_password(service, ACCOUNT_FILE_KEY_NAME)
                if backend.get_password(service, ACCOUNT_FILE_KEY_NAME) is not None:
                    raise AccountStorageError("系统密码管理器仍保留旧的账户加密密钥。")
        except NoKeyringError:
            return
        except AccountStorageError:
            raise
        except Exception as exc:
            raise AccountStorageError("无法清理旧的账户加密密钥。") from exc

    def _backup_unreadable(self) -> Path:
        try:
            return self._write_temporary(self.path.read_bytes(), prefix="accounts-recovery-", suffix=".json")
        except OSError as exc:
            raise AccountStorageError("无法备份原账户文件，请检查存储空间和目录权限。") from exc

    def _replace_file(self, data: bytes) -> None:
        temp_path = self._write_temporary(data, prefix=".accounts-", suffix=".tmp")
        try:
            os.replace(temp_path, self.path)
        except OSError:
            with suppress(OSError):
                temp_path.unlink(missing_ok=True)
            raise

    def _write_temporary(self, data: bytes, *, prefix: str, suffix: str) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=prefix, suffix=suffix, dir=self.path.parent, delete=False
            ) as temp:
                temp_path = Path(temp.name)
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
        except OSError:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)
            raise
        return temp_path


def _slot_aad(slot: int) -> bytes:
    return _AAD if slot == 0 else _AAD + b":1"


def _encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
