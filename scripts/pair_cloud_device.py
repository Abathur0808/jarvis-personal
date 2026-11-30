"""Windows-only account pairing pilot; DPAPI protects credentials at rest."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import getpass
import json
import os
import re
import subprocess
from pathlib import Path
import sys
import tempfile
import time
import webbrowser

import httpx

ORIGIN = "https://jarvis-personal.go.altare.global"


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


def save(record):
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    encrypted = dpapi(json.dumps(record).encode())
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as fh:
            temp = Path(fh.name)
            fh.write(encrypted)
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read():
    return json.loads(dpapi(path().read_bytes(), decrypt=True))


def get_account(client, record):
    if record.get("origin") != ORIGIN:
        raise RuntimeError("Origen inesperado.")
    headers = {"Authorization": "Bearer " + record["token"]}
    response = client.get(ORIGIN + "/device/me", headers=headers)
    response.raise_for_status()
    account = response.json()
    if account["user_id"] != record["user_id"]:
        raise RuntimeError("Identidad inesperada.")
    memory = client.get(ORIGIN + "/device/memory", headers=headers)
    memory.raise_for_status()
    result = memory.json()
    if result["user_id"] != account["user_id"]:
        raise RuntimeError("Identidad de memoria inesperada.")
    return account, result["memories"]


def stream_test(client, record, message):
    if record.get("origin") != ORIGIN:
        raise RuntimeError("Origen inesperado.")
    started = time.perf_counter()
    first = None
    done = False
    with client.stream("POST", ORIGIN + "/device/chat/stream",
                       headers={"Authorization": "Bearer " + record["token"],
                                "Accept": "application/x-ndjson"},
                       json={"message": message}, timeout=60) as response:
        response.raise_for_status()
        if not response.headers.get("content-type", "").startswith("application/x-ndjson"):
            raise RuntimeError("Formato inesperado.")
        for line in response.iter_lines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("type") == "error":
                raise RuntimeError("La generación se interrumpió.")
            if event.get("user_id") != record["user_id"]:
                raise RuntimeError("Identidad inesperada.")
            if event["type"] == "fragment":
                if first is None:
                    first = time.perf_counter() - started
                print(event["text"], end=" ", flush=True)
            elif event["type"] == "done":
                done = True
                print("\nProveedor:", event["provider"])
                break
    if not done:
        raise RuntimeError("Flujo incompleto.")
    if first is not None:
        print(f"Primer fragmento: {first:.2f} s")
    print(f"Tiempo total: {time.perf_counter()-started:.2f} s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", action="store_true", help="Comprobar vínculo guardado")
    parser.add_argument("--chat", action="store_true", help="Probar streaming con el vínculo existente")
    parser.add_argument("--clipboard", action="store_true", help="Leer el código del portapapeles de Windows")
    args = parser.parse_args()
    if os.name != "nt":
        print("Esta utilidad requiere Windows.")
        return 1
    try:
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            if args.chat:
                record = read()
                message = input("Mensaje para JARVIS: ").strip()
                if not message:
                    return 1
                stream_test(client, record, message)
                return 0
            if args.status:
                account, memory = get_account(client, read())
            else:
                if path().exists():
                    print("Ya existe un vínculo local. Usa --status para consultarlo.")
                    return 1
                expected = input("Correo de Google que quieres vincular: ").strip().casefold()
                print("Genera un código en el portal. No lo compartas.")
                webbrowser.open(ORIGIN + "/account/devices")
                if args.clipboard:
                    input("Copia el código del portal y vuelve aquí. Presiona Enter (sin pegar): ")
                    code = subprocess.check_output(
                        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
                        text=True, timeout=10, stderr=subprocess.DEVNULL,
                    ).strip()
                else:
                    code = getpass.getpass("Pega el código de vinculación: ").strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
                    print("Código inválido: copia únicamente los 43 caracteres del portal. No se envió al servidor.")
                    return 1
                response = client.post(ORIGIN + "/device/pair", json={"code": code, "name": "OMEN Windows"})
                response.raise_for_status()
                paired = response.json()
                record = {"origin": ORIGIN, "token": paired["device_token"], "user_id": paired["user_id"]}
                account, memory = get_account(client, record)
                if account["email"].casefold() != expected:
                    print("La cuenta no coincide. No se guardó el vínculo. Revoca el dispositivo desde el portal de esa cuenta.")
                    return 1
                save(record)
            print("Cuenta vinculada:", account["email"])
            print("Dispositivo:", account["device_name"])
            print("Película favorita:", memory.get("pelicula_favorita", "Sin recuerdo"))
            print("Credencial protegida por Windows DPAPI. No se modificó JARVIS de escritorio.")
        return 0
    except httpx.HTTPStatusError as exc:
        print("El servidor respondió HTTP", exc.response.status_code)
    except Exception:
        print("No se pudo completar la vinculación. No se mostrarán credenciales ni códigos.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
