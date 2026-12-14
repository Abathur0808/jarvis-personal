"""Supervised browser operations on visible, per-profile sessions."""
import hashlib
import json
import time
import re
from urllib.parse import urljoin, urlsplit

from backend.computer.adapters import ComputerError, _run, resolve_native

_INSTAGRAM = "https://www.instagram.com"
_HANDLE = r"[a-z0-9_](?:[a-z0-9._]{0,28}[a-z0-9_])?"
_PROFILE = re.compile(rf"^(?:abre|visita|busca) (?:el perfil (?:de )?)?@?({_HANDLE}) en instagram$")
_DRAFT = re.compile(r"^(?:prepara|redacta) (?:un |el )?borrador (?:de mensaje )?en instagram(?:\s*[:,]\s*|\s+)(.+)$", re.I | re.S)
_SOCIAL = {"abre instagram": "/", "abre mis mensajes de instagram": "/direct/inbox/",
           "abre la bandeja de instagram": "/direct/inbox/", "abre el explorador de instagram": "/explore/"}
_SEND = "confirma el envio del borrador de instagram"
_READ_CHAT = "lee la conversacion de instagram"
_CANCEL = "cancela el envio del borrador de instagram"
_MESSAGE = '[contenteditable="true"][role="textbox"][aria-label="Mensaje"], [contenteditable="true"][role="textbox"][aria-label="Message"], [contenteditable="true"][role="textbox"][aria-placeholder="Mensaje..."], [contenteditable="true"][role="textbox"][aria-placeholder="Message..."]'


# All page code is fixed. Arguments are serialized as data. Check the origin,
# conversation and exact editor value in the same JS task as the one-shot click.
_CONFIRM = """([origin, path, selector, message, verify, before]) => {
    if (location.origin !== origin || location.pathname !== path) return {state: 'changed'};
    const editors = document.querySelectorAll(selector);
    if (editors.length !== 1) return {state: 'changed'};
    const editor = editors[0];
    const value = editor.innerText.trim();
    const scope = editor.closest('main,[role=main]') || document.body;
    const copies = Array.from(scope.querySelectorAll('[dir=auto]')).filter(el =>
        !editor.contains(el) && !el.contains(editor) && el.innerText?.trim() === message
    ).length;
    if (verify) return {state: !value && copies > before ? 'observed' : 'pending'};
    if (value !== message || !editor.getClientRects().length) return {state: 'changed'};
    const buttons = Array.from(scope.querySelectorAll('button,[role=button]')).filter(el =>
        ['Enviar', 'Send'].includes((el.getAttribute('aria-label') || el.innerText || '').trim())
        && el.getClientRects().length && !el.disabled && el.getAttribute('aria-disabled') !== 'true'
    );
    if (buttons.length !== 1) return {state: 'ambiguous'};
    buttons[0].click();
    return {state: 'clicked', before: copies};
}"""


def browser_intent(normalized):
    if normalized in _SOCIAL or _PROFILE.fullmatch(normalized) or normalized in ("prepara una publicacion en instagram", _SEND, _READ_CHAT, _CANCEL):
        return "instagram"
    if re.match(r"^(?:prepara|redacta) (?:un |el )?borrador (?:de mensaje )?en instagram\b", normalized):
        return "instagram"
    if normalized in ("lee la pagina del navegador", "muestra los enlaces del navegador") or normalized.startswith("sigue el enlace "):
        return "browser_step"
    return None


def session(user, social=False):
    suffix = hashlib.sha256(user.encode()).hexdigest()[:24]
    return ("jarvis-instagram-" if social else "jarvis-web-") + suffix


class VisibleBrowser:
    def __init__(self, user, social, allowed):
        self.allowed = allowed
        self.exe = resolve_native("agent-browser")
        self.args = ["--session", session(user, social), "--headed"]

    def call(self, *args, timeout=6):
        if not self.allowed():
            raise ComputerError("El control del navegador se desactivó.")
        return _run(self.exe, [*self.args, *args], timeout=timeout)

    def current(self):
        return self.call("get", "url")

    def instagram_page(self):
        page = urlsplit(self.current())
        if page.scheme != "https" or page.netloc != "www.instagram.com":
            raise ComputerError("Abre Instagram en la ventana de JARVIS primero.")
        return page.path

    def open_instagram(self, path):
        self.call("open", _INSTAGRAM + path, timeout=20)
        actual = self.instagram_page()
        if actual.startswith(("/accounts/login", "/challenge", "/accounts/onetap")):
            return "Completa el acceso en la ventana de Instagram y repite la orden."
        if actual.rstrip("/") != path.rstrip("/"):
            raise ComputerError("Instagram abrió otra pantalla. Revisa la ventana.")
        return "Abrí Instagram y verifiqué la dirección solicitada."

    def instagram(self, text, normalized, drafts, owner):
        if normalized == _READ_CHAT:
            path = self.instagram_page()
            if not re.fullmatch(r"/direct/t/[0-9]+/?", path):
                return "Abre la conversación que quieres que lea."
            expression = """(() => {
                if (location.origin !== 'https://www.instagram.com' || location.pathname !== PATH) return '';
                const rows = [...document.querySelectorAll('[role="row"]')];
                return rows.slice(-4).map(row => row.innerText.trim()).filter(Boolean).join(' · ').slice(-1000);
            })()""".replace("PATH", json.dumps(path))
            envelope = json.loads(self.call("eval", expression, "--json"))
            return envelope["data"]["result"] or "No pude leer mensajes en la conversación abierta."
        saved = drafts.pop(owner, None)
        if normalized == _CANCEL:
            return "Cancelé el envío. Puedes editar el texto en Instagram."
        if normalized == _SEND:
            if not saved:
                return "Primero prepara un borrador en esta sesión de JARVIS."
            path, message, expires = saved
            if time.monotonic() >= expires or self.instagram_page() != path or self.call("get", "text", _MESSAGE) != message:
                return "El borrador caducó, cambió el texto o cambió la conversación. Revisa Instagram."
            result = self.confirm_message(path, message)
            if result.get("state") != "clicked":
                return "Revisa el destinatario y el borrador en la ventana de Instagram."
            for _ in range(5):
                status = self.confirm_message(path, message, before=result["before"])
                if status.get("state") == "observed":
                    return "Instagram mostró el mensaje en la conversación."
                if status.get("state") == "changed":
                    break
                time.sleep(0.2)
            return "Pulsé Enviar. Revisa la conversación antes de volver a intentarlo."

        if normalized in _SOCIAL:
            return self.open_instagram(_SOCIAL[normalized])
        profile = _PROFILE.fullmatch(normalized)
        if profile:
            return self.open_instagram("/" + profile[1] + "/")
        if normalized == "prepara una publicacion en instagram":
            result = self.open_instagram("/")
            if self.instagram_page() != "/":
                return result
            self.click_named("link|button", {"Crear", "Create", "Nueva publicación", "New post"})
            if self.call("get", "count", 'input[type="file"]') == "0":
                self.click_named("link|button|menuitem", {"Publicación", "Post"})
            if self.call("get", "count", 'input[type="file"]') == "0":
                raise ComputerError("Revisa el menú Crear en Instagram.")
            self.instagram_page()
            return "El selector de Instagram está listo. Elige la foto y revisa la publicación en la ventana."

        draft = _DRAFT.fullmatch(re.sub(r"^(?:jarvis|yarvis|yarbis)[, ]+", "", text.strip(), flags=re.I))
        if not draft or not 1 <= len(draft[1].strip()) <= 1500:
            return "Di «prepara un borrador en Instagram, » seguido del mensaje."
        path = self.instagram_page()
        if not re.fullmatch(r"/direct/t/[0-9]+/?", path):
            return "Abre la conversación de destino en la bandeja de Instagram y repite la orden."
        if self.call("get", "count", _MESSAGE) != "1":
            raise ComputerError("No pude identificar un único campo de mensaje.")
        if self.call("get", "text", _MESSAGE).strip():
            return "Ya hay un borrador en esa conversación. Revísalo antes de dictar otro."
        message = draft[1].strip()
        if self.instagram_page() != path:
            raise ComputerError("La conversación cambió.")
        self.call("fill", _MESSAGE, message)
        if self.instagram_page() != path or self.call("get", "text", _MESSAGE) != message:
            raise ComputerError("Revisa el borrador en la ventana. No pude verificar su contenido.")
        if not self.allowed():
            raise ComputerError("El control se desactivó.")
        drafts.clear()
        drafts[owner] = (path, message, time.monotonic() + 120)
        return "Revisa el texto y el destinatario en la ventana. Para enviarlo, di «confirma el envío del borrador de Instagram»."

    def confirm_message(self, path, message, *, before=None):
        args = [_INSTAGRAM, path, _MESSAGE, message, before is not None, before or 0]
        expression = "(" + _CONFIRM + ")(" + json.dumps(args) + ")"
        envelope = json.loads(self.call("eval", expression, "--json"))
        if not envelope.get("success"):
            raise ComputerError("Revisa el estado del mensaje en Instagram.")
        return envelope["data"]["result"]

    def click_named(self, roles, labels):
        snapshot = self.call("snapshot", "-i")
        pattern = rf'^\s*-?\s*(?:{roles}) "([^"\n]+)" \[ref=(e\d+)\]'
        refs = [ref for label, ref in re.findall(pattern, snapshot, re.M) if label in labels]
        if len(refs) != 1:
            raise ComputerError("No pude identificar el control de publicación. Revisa la ventana de Instagram.")
        self.instagram_page()
        self.call("click", "@" + refs[0])

    def public_step(self, normalized, normalize):
        current = self.current()
        if urlsplit(current).scheme != "https":
            return "Primero abre una página o haz una búsqueda en el navegador de JARVIS."
        if normalized == "lee la pagina del navegador":
            body = self.call("get", "text", "body")
            if self.current() != current:
                raise ComputerError("La página cambió durante la lectura.")
            return " ".join(body.split())[:1400] or "La página no mostró texto."
        snapshot = self.call("snapshot", "-i")
        links = re.findall(r'^\s*-?\s*link "([^"\n]+)" \[ref=(e\d+)\]', snapshot, re.M)
        if normalized == "muestra los enlaces del navegador":
            return "Enlaces visibles: " + " · ".join(name[:100] for name, _ in links[:12]) if links else "No encontré enlaces con nombre."
        name = normalized.removeprefix("sigue el enlace ").strip('«»"')
        refs = [ref for label, ref in links if normalize(label) == name]
        if len(refs) != 1 or self.current() != current:
            return "Necesito el nombre de un enlace que aparezca una sola vez en la página actual."
        href = self.call("get", "attr", "@" + refs[0], "href")
        target = urljoin(current, href)
        dest = urlsplit(target)
        if not href or dest.scheme != "https" or not dest.hostname or dest.username is not None or dest.password is not None:
            return "Ese enlace no tiene un destino HTTPS válido."
        self.call("open", target, timeout=20)
        actual = urlsplit(self.current())
        if actual.scheme != "https" or actual.netloc != dest.netloc:
            raise ComputerError("El enlace redirigió a otro destino. Revisa la ventana.")
        return "Abrí el enlace en " + actual.netloc + "."
