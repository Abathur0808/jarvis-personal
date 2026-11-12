"""Captura puntual y metadatos de ventana activa.

No captura en segundo plano, no guarda archivos y no inicia ningún hilo.
El llamador debe invocar capture_once() explícitamente y decidir qué hacer
con el objeto PIL devuelto. all_screens=True incluye el escritorio virtual
completo y debe usarse solo cuando el usuario lo haya solicitado.
"""
from __future__ import annotations

import asyncio
import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageGrab


@dataclass(frozen=True)
class ActiveWindow:
    title: str
    process_id: int
    handle: int
    process_name: str | None = None


@dataclass(frozen=True)
class ScreenCapture:
    image: Image.Image
    width: int
    height: int
    mode: str
    captured_at: float
    all_screens: bool


class ScreenAdapter:
    """Adaptador de captura manual, sin persistencia ni captura continua."""

    name = "windows-pillow"

    def capabilities(self) -> dict[str, Any]:
        return {
            "capture_once": True,
            "all_screens": os.name == "nt",
            "active_window_metadata": os.name == "nt",
            "continuous_capture": False,
            "persistent_storage": False,
        }

    async def capture_once(self, *, all_screens: bool = False) -> ScreenCapture:
        """Captura una imagen en memoria. Nunca escribe en disco."""
        if all_screens and os.name != "nt":
            raise NotImplementedError("La captura del escritorio virtual requiere Windows.")
        image = await asyncio.to_thread(
            ImageGrab.grab,
            all_screens=all_screens,
        )
        return ScreenCapture(
            image=image,
            width=image.width,
            height=image.height,
            mode=image.mode,
            captured_at=time.time(),
            all_screens=all_screens,
        )

    async def get_active_window(self) -> ActiveWindow | None:
        """Devuelve título, PID y HWND de la ventana foreground en Windows."""
        if os.name != "nt":
            return None
        return await asyncio.to_thread(self._get_active_window_windows)

    @staticmethod
    def _get_active_window_windows() -> ActiveWindow | None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        length = user32.GetWindowTextLengthW(hwnd)
        title_buffer = ctypes.create_unicode_buffer(max(length + 1, 2))
        user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))

        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        pid = int(process_id.value)

        process_name: str | None = None
        if pid:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                try:
                    size = ctypes.c_ulong(32768)
                    path_buffer = ctypes.create_unicode_buffer(size.value)
                    if kernel32.QueryFullProcessImageNameW(
                        handle, 0, path_buffer, ctypes.byref(size)
                    ):
                        process_name = os.path.basename(path_buffer.value)
                finally:
                    kernel32.CloseHandle(handle)

        return ActiveWindow(
            title=title_buffer.value,
            process_id=pid,
            handle=int(hwnd),
            process_name=process_name,
        )

    async def stop(self) -> None:
        """Interfaz uniforme; las capturas puntuales no dejan procesos activos."""
        return None
