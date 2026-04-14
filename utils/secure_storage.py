import os
import base64
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# На Windows используем DPAPI через ctypes
try:
    import ctypes
    import ctypes.wintypes as wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    CryptProtectData = _crypt32.CryptProtectData
    CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),  # pDataIn
        wintypes.LPCWSTR,  # szDataDescr
        ctypes.POINTER(DATA_BLOB),  # pOptionalEntropy
        ctypes.c_void_p,  # pvReserved
        ctypes.c_void_p,  # pPromptStruct
        wintypes.DWORD,  # dwFlags
        ctypes.POINTER(DATA_BLOB),  # pDataOut
    ]
    CryptProtectData.restype = wintypes.BOOL

    CryptUnprotectData = _crypt32.CryptUnprotectData
    CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),  # pDataIn
        ctypes.POINTER(wintypes.LPWSTR),  # ppszDataDescr
        ctypes.POINTER(DATA_BLOB),  # pOptionalEntropy
        ctypes.c_void_p,  # pvReserved
        ctypes.c_void_p,  # pPromptStruct
        wintypes.DWORD,  # dwFlags
        ctypes.POINTER(DATA_BLOB),  # pDataOut
    ]
    CryptUnprotectData.restype = wintypes.BOOL

    LocalFree = _kernel32.LocalFree
    LocalFree.argtypes = [wintypes.HLOCAL]
    LocalFree.restype = wintypes.HLOCAL

    def _to_blob(data: bytes) -> DATA_BLOB:
        if not data:
            return DATA_BLOB(0, None)
        buffer = ctypes.create_string_buffer(data)
        return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))

    def _from_blob(blob: DATA_BLOB) -> bytes:
        if not blob.pbData:
            return b""
        ptr = ctypes.cast(blob.pbData, ctypes.c_void_p)
        try:
            return ctypes.string_at(ptr.value, blob.cbData)
        finally:
            LocalFree(blob.pbData)

    def _win_protect(plain: bytes, entropy: Optional[bytes]) -> bytes:
        in_blob = _to_blob(plain)
        out_blob = DATA_BLOB()
        ent_blob = _to_blob(entropy or b"")
        ok = CryptProtectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob) if entropy else None,
            None,
            None,
            0,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError("CryptProtectData failed")
        return _from_blob(out_blob)

    def _win_unprotect(cipher: bytes, entropy: Optional[bytes]) -> bytes:
        in_blob = _to_blob(cipher)
        out_blob = DATA_BLOB()
        desc = wintypes.LPWSTR()
        ent_blob = _to_blob(entropy or b"")
        ok = CryptUnprotectData(
            ctypes.byref(in_blob),
            ctypes.byref(desc),
            ctypes.byref(ent_blob) if entropy else None,
            None,
            None,
            0,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError("CryptUnprotectData failed")
        # desc может быть выделен системой; освобождение не критично, но освободим при возможности
        if desc:
            try:
                LocalFree(desc)
            except Exception:
                pass
        return _from_blob(out_blob)

    _WINDOWS_AVAILABLE = True
except Exception:
    _WINDOWS_AVAILABLE = False


class SecureStorage:
    """Простое защищённое хранилище секретов поверх SettingsManager.

    На Windows шифрует значения с помощью DPAPI (привязка к учётной записи пользователя).
    На других ОС хранит в base64 (безопасность ограничена, но сохраняется совместимость).
    """

    def __init__(
        self,
        settings_manager,
        namespace: str = "auth",
        entropy_tag: str = "Screph::auth",
    ):
        self.settings = settings_manager
        self.namespace = namespace.strip().replace(" ", "_") or "auth"
        self._entropy = entropy_tag.encode("utf-8")

    def _key(self, key: str) -> str:
        return f"secure.{self.namespace}.{key}"

    def set_secret(self, key: str, value: Optional[str]) -> bool:
        try:
            if not value:
                self.delete_secret(key)
                return True
            raw = value.encode("utf-8")
            if os.name == "nt" and _WINDOWS_AVAILABLE:
                cipher = _win_protect(raw, self._entropy)
            else:
                # Fallback: нешифрованный base64 для совместимости
                cipher = raw
            encoded = base64.b64encode(cipher).decode("ascii")
            self.settings.set_setting(self._key(key), encoded)
            return True
        except Exception as e:
            logger.error(f"SecureStorage.set_secret error: {e}")
            return False

    def get_secret(self, key: str) -> str:
        try:
            encoded = self.settings.get_setting(self._key(key), "")
            if not encoded:
                return ""
            cipher = base64.b64decode(encoded)
            if os.name == "nt" and _WINDOWS_AVAILABLE:
                plain = _win_unprotect(cipher, self._entropy)
            else:
                plain = cipher
            return plain.decode("utf-8")
        except Exception as e:
            logger.error(f"SecureStorage.get_secret error: {e}")
            return ""

    def delete_secret(self, key: str) -> None:
        try:
            self.settings.set_setting(self._key(key), "")
        except Exception as e:
            logger.error(f"SecureStorage.delete_secret error: {e}")
