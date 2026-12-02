"""Read the paired Windows device credential without exporting its token."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re

ORIGIN = "https://jarvis-personal.chilecentral.cloudapp.azure.com"

class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Esta utilidad requiere Windows.")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.POINTER(Blob)
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    if decrypt:
        fn = crypt.CryptUnprotectData
        fn.argtypes = [pointer, ctypes.c_void_p, pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pointer]
    else:
        fn = crypt.CryptProtectData
        fn.argtypes = [pointer, wintypes.LPCWSTR, pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pointer]
    fn.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))


def path():
    return Path(os.environ["LOCALAPPDATA"]) / "JARVIS" / "cloud-device-v1.dpapi"


def read_device_credential():
    try:
        record = json.loads(dpapi(path().read_bytes(), decrypt=True))
        if (record["origin"] != ORIGIN
                or not re.fullmatch(r"d_[A-Za-z0-9_-]{43}", record["token"])
                or not re.fullmatch(r"g_[a-f0-9]{64}", record["user_id"])):
            raise ValueError()
        return record
    except Exception:
        raise ValueError("Vínculo cloud no disponible o inválido; comprueba el dispositivo.") from None
