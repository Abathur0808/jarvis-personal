"""Explicit local voice actions; never execute model-generated commands."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re
import stat
import threading
import time
import unicodedata
from urllib.parse import urlencode, urlsplit, parse_qs

from backend.computer.browser_steps import VisibleBrowser, browser_intent, session
from backend.computer.adapters import ComputerError, _run, resolve_native

_APPROVE = {"si", "si autorizo", "autorizo", "confirmo", "si confirmo", "si hazlo"}
_REJECT = {"no", "no autorizo", "cancela", "cancelar", "no lo hagas"}
_SITES = {"google": "https://www.google.com/", "youtube": "https://www.youtube.com/",
          "wikipedia": "https://es.wikipedia.org/", "github": "https://github.com/"}
_ACTION = re.compile(r"^(?:(?:puedes|podrias|quiero que|necesito que|por favor) )?(?:abre|abrir|navega|navegar|entra|entrar|ir|ve a|accede|mueve|mover|manda|envia|lleva|elimina|eliminar|borra|borrar|copia|renombra|descarga|instala|cierra|apaga|reinicia|haz clic|pulsa|escribe|ejecuta|formatea|desinstala)\b")


def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = " ".join(text.strip(" \t\n¡!¿?.").split())
    return re.sub(r"^(?:jarvis|yarvis|yarbis)[, ]+", "", text)


def action_kind(text):
    q = normalize(text)
    step = browser_intent(q)
    if step:
        return step
    if re.search(r"\b(?:navegar|navegas|navegacion|acceder|acceso)\b.*\b(?:internet|web|navegador)\b", q) and re.search(r"\b(?:puedes|eres capaz|tienes|sabes|capacidad)\b", q):
        return "capabilities"
    if _ACTION.match(q):
        if "papelera" in q and re.search(r"\b(?:mueve|mover|manda|envia|lleva|elimina|eliminar|borra|borrar)\b", q):
            return "recycle"
        if re.search(r"\b(?:abre|abrir|navega|navegar|entra|entrar|accede|ve a|ir)\b", q):
            return "open"
        if re.match(r"^(?:escribe|ejecuta)\b", q) and not re.search(r"\b(?:archivo|aplicacion|escritorio|computador|programa|comando|terminal|prueba|navegador)\b", q):
            return None
        return "unsupported"
    if re.match(r"^(?:busca|buscar) (?:en el navegador|en google) ", q):
        return "search"
    return None


def filename_from(text):
    # Single basename only. No paths, wildcards, alternate data streams.
    q = re.sub(r"\s+punto\s+(png|jpg|jpeg|webp|gif|txt|pdf|docx|xlsx|zip|mp3|wav|mp4)\b", r".\1", text, flags=re.I)
    q = re.sub(r"\b(cap)\s+(uno|1)\.png\b", r"\g<1>1.png", q, flags=re.I)
    names = re.findall(r"(?<![\w./\\:-])([A-Za-z0-9][A-Za-z0-9_-]{0,79}\.(?:png|jpg|jpeg|webp|gif|txt|pdf|docx|xlsx|zip|mp3|wav|mp4))(?![\w./\\:-])", q, re.I)
    if len(names) != 1 or re.search(r"[\\/:*]", q):
        return None
    return names[0]


@dataclass(frozen=True)
class Target:
    path: Path
    identity: tuple


def file_identity(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or path.is_symlink() or getattr(s, "st_file_attributes", 0) & 0x400:
        raise ComputerError("Solo se admite un archivo normal, no enlaces ni accesos especiales.")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def desktop_target(name):
    if os.name != "nt":
        raise ComputerError("La papelera de escritorio requiere Windows.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\.[A-Za-z0-9]{1,5}", name):
        raise ComputerError("Nombre de archivo no admitido.")
    try:
        from win32com.shell import shell, shellcon
        import win32file
    except ImportError as exc:
        raise ComputerError("Falta pywin32; no se ha movido ningún archivo.") from exc
    desktop = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0)).resolve(strict=True)
    if win32file.GetDriveType(str(desktop.anchor)) != 3:
        raise ComputerError("El escritorio no está en una unidad local fija.")
    path = desktop / name
    if not path.exists():
        raise ComputerError(f"No encontré {name} en su escritorio personal.")
    return Target(path, file_identity(path))


def _recycle_count(path, client):
    folder = client.Dispatch("Shell.Application").NameSpace(10)
    if folder is None:
        raise ComputerError("No pude consultar la papelera.")
    count = 0
    for item in folder.Items():
        original_dir = str(item.ExtendedProperty("System.Recycle.DeletedFrom") or "")
        names = (str(item.ExtendedProperty("System.FileName") or ""), str(item.Name or ""))
        if os.path.normcase(os.path.normpath(original_dir)) == os.path.normcase(str(path.parent)) and any(
                n.casefold() == path.name.casefold() for n in names):
            count += 1
    return count


def recycle_target(target, allowed):
    """Windows IFileOperation RECYCLEONDELETE only; never unlink/remove.
    Verify source disappearance and new matching bin entry, or report uncertain.
    """
    import pythoncom
    from win32com import client
    from win32com.shell import shell
    pythoncom.CoInitialize()
    try:
        path = target.path
        if not allowed() or file_identity(path) != target.identity:
            raise ComputerError("El archivo cambió o la autorización ya no es válida. No lo he movido.")
        before = _recycle_count(path, client)
        op = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                                       pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation)
        # FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE | FOF_NOERRORUI |
        # FOF_SILENT | FOF_NOCONFIRMATION. No permanent-delete fallback.
        op.SetOperationFlags(0x00080000 | 0x00100000 | 0x0400 | 0x0004 | 0x0010)
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
        op.DeleteItem(item, None)
        if not allowed() or file_identity(path) != target.identity:
            raise ComputerError("El archivo cambió o se canceló la autorización.")
        result = op.PerformOperations()
        if result or op.GetAnyOperationsAborted():
            raise ComputerError("Windows no confirmó la operación de papelera.")
        for _ in range(8):
            if not path.exists() and _recycle_count(path, client) > before:
                return True
            time.sleep(0.15)
        raise ComputerError("Windows terminó la operación, pero no pude verificar la nueva entrada en la papelera.")
    finally:
        pythoncom.CoUninitialize()


def browser_url(text, kind):
    q = normalize(text)
    if kind == "search":
        terms = re.sub(r"^(?:busca|buscar) (?:en el navegador|en google) ", "", q).strip()
        if not terms or len(terms) > 300 or re.search(r"\b(?:contrasena|password|token|credenciales|rut|tarjeta|api key|clave)\b", terms):
            return None
        return "https://www.google.com/search?" + urlencode({"q": terms})
    match = re.fullmatch(r"(?:(?:puedes|podrias|por favor) )?(?:abre|abrir|navega|navegar|entra|entrar|accede|ve a|ir)(?: a| en)? (google|youtube|wikipedia|github)(?: por favor)?", q)
    return _SITES[match.group(1)] if match else None


_BROWSER_LOCK = threading.Lock()


def open_browser(url, allowed, user="default"):
    if not allowed():
        raise ComputerError("Navegación no autorizada.")
    if not _BROWSER_LOCK.acquire(blocking=False):
        raise ComputerError("El navegador está ocupado.")
    try:
        exe = resolve_native("agent-browser")
        args = ["--session", session(user), "--headed"]
        if not allowed():
            raise ComputerError("Navegación cancelada.")
        _run(exe, [*args, "open", url], timeout=20)
        actual = _run(exe, [*args, "get", "url"], timeout=5)
        target, final = urlsplit(url), urlsplit(actual)
        if final.scheme != "https" or final.hostname != target.hostname:
            raise ComputerError("La página cambió de destino; no puedo confirmar la navegación solicitada.")
        if target.path == "/search" and (final.path != "/search" or parse_qs(final.query).get("q") != parse_qs(target.query).get("q")):
            raise ComputerError("El buscador no mostró la búsqueda solicitada.")
        return actual
    finally:
        _BROWSER_LOCK.release()


@dataclass(frozen=True)
class Pending:
    user: str
    thread: str | None
    target: Target
    expires: float


class VoiceActions:
    def __init__(self):
        self._lock = threading.RLock()
        self._pending = None
        self._drafts = {}

    def clear(self):
        with self._lock:
            self._pending = None
            self._drafts.clear()

    def pending(self, user):
        with self._lock:
            p = self._pending
            if p is not None and (p.expires <= time.monotonic() or p.user != user):
                self._pending = None
                p = None
            return p

    def run(self, user, thread, text, allowed, *, memory_pending=False):
        q, kind = normalize(text), action_kind(text)
        with self._lock:
            p = self.pending(user)
            if p is not None:
                if p.thread != thread or not allowed():
                    self.clear()
                    return "Señor, cancelé la autorización anterior. No he movido el archivo."
                if q in _REJECT:
                    self.clear()
                    return "Señor, operación cancelada. No he movido el archivo."
                if q not in _APPROVE:
                    return f"Señor, sigue pendiente mover {p.target.path.name} a la papelera. Diga sí autorizo o no."
                self.clear()
            else:
                if kind == "capabilities":
                    return ("Puedo navegar por enlaces, leer páginas, investigar fuentes y preparar mensajes en Instagram. "
                            "También puedo abrir Google, YouTube, Wikipedia y GitHub.") if allowed() else "Señor, la navegación está deshabilitada para esta sesión."
                if not allowed():
                    return "Señor, el control del computador no está autorizado o está desactivado."
                if kind == "recycle":
                    if memory_pending:
                        return "Señor, primero resuelva la confirmación de memoria pendiente; no he movido ningún archivo."
                    name = filename_from(text)
                    if not name or "escritorio" not in q:
                        return "Señor, indique un único archivo con su nombre y extensión en el escritorio personal. No he movido nada."
                    try:
                        target = desktop_target(name)
                    except (ComputerError, OSError) as exc:
                        return f"Señor, no puedo preparar la operación. {exc}"
                    self._pending = Pending(user, thread, target, time.monotonic() + 60)
                    return f"Señor, encontré {target.path.name} en su escritorio. ¿Autoriza enviarlo a la papelera? Diga sí autorizo o no."
                if kind not in ("open", "search", "instagram", "browser_step"):
                    return "Señor, esa acción aún no está habilitada. No he realizado ningún cambio."
        try:
            if p is not None:
                if p.expires <= time.monotonic() or not allowed():
                    return "Señor, la autorización caducó o fue cancelada. No he movido el archivo."
                verified = recycle_target(p.target, lambda: allowed() and time.monotonic() < p.expires)
                if verified:
                    return f"Señor, envié {p.target.path.name} a la papelera y comprobé que ya no está en el escritorio."
                return "Señor, no pude verificar la operación de papelera."
            if kind in ("instagram", "browser_step"):
                if not _BROWSER_LOCK.acquire(blocking=False):
                    raise ComputerError("El navegador está ocupado.")
                try:
                    browser = VisibleBrowser(user, kind == "instagram", allowed)
                    if kind == "instagram":
                        return browser.instagram(text, q, self._drafts, (user, thread))
                    return browser.public_step(q, normalize)
                finally:
                    _BROWSER_LOCK.release()
            url = browser_url(text, kind)
            if not url:
                return "Señor, por ahora puedo abrir Google, YouTube, Wikipedia o GitHub. No he abierto otra página."
            open_browser(url, allowed, user)
            return "Señor, abrí el navegador y comprobé que llegó a la página solicitada."
        except ComputerError as exc:
            return f"Señor, no puedo confirmar que la acción se haya completado. {exc}"
        except Exception:
            return "Señor, la operación produjo un error. No puedo confirmar que se haya completado."
