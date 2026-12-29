"""Per-Windows-user DPAPI storage. Never writes unencrypted API credentials."""
import ctypes
import json
import os
import threading
from pathlib import Path
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _protect(data, decrypt=False):
    if os.name != "nt":
        raise RuntimeError("Trvalé uloženie kľúčov je v tejto verzii dostupné vo Windows.")
    buff = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buff, ctypes.POINTER(ctypes.c_byte)))
    result = Blob()
    if decrypt:
        ok = ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    else:
        ok = ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), "ReelStudio", None, None, None, 1, ctypes.byref(result))
    if not ok:
        raise RuntimeError("Windows nedokázal bezpečne uložiť alebo načítať prihlasovacie údaje.")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)


class SecretStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.values = {}
        if self.path.is_file():
            self.values = json.loads(_protect(self.path.read_bytes(), True).decode("utf-8"))

    def get(self, name, default=None):
        with self.lock:
            return self.values.get(name, default)

    def set(self, name, value):
        with self.lock:
            old = dict(self.values)
            self.values[name] = value
            try:
                encoded = _protect(json.dumps(self.values).encode("utf-8"))
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_bytes(encoded)
                os.replace(tmp, self.path)
            except Exception:
                self.values = old
                raise
