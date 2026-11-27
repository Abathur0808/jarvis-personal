"""Gestión de dispositivos de audio (MARK 7.5).

Selección independiente de micrófono y salida, detección de cambios del
dispositivo predeterminado de Windows y clasificación de micrófonos
conocidos (AVerMedia AM310, Intel/Realtek integrado).

NO modifica el motor full-duplex ni los parámetros de producción. Es una
capa de gestión de dispositivos que el ``VoiceManager`` y la API usan.

Detección de cambios de salida:
- Preferencia: notificaciones nativas de Windows vía ``pycaw``
  (``IMMNotificationClient``) cuando está disponible.
- Respaldo: sondeo periódico de ``sounddevice.default.device`` (PortAudio
  WASAPI refleja el predeterminado de Windows en cada consulta).
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np  # noqa: F401  (re-exportado para consumidores)

from backend.voice.audio import AudioDevice, AudioManager

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Clasificación de micrófonos
# ---------------------------------------------------------------------------

_AVER_TOKENS = ("am310", "avermedia", "aver media")
_INTEL_TOKENS = (
    "intel", "smart sound", "realtek", "sonido intel", "micrófono de tecnología",
    "microfono de tecnologia", "varios micrófonos",
)


def classify_mic(name: str) -> str:
    """Clasifica un micrófono por su nombre. Devuelve 'aver' | 'intel' | 'other'.

    No asume unicidad del nombre: usa tokens robustos y case-insensitive.
    """
    n = (name or "").lower()
    if any(t in n for t in _AVER_TOKENS):
        return "aver"
    if any(t in n for t in _INTEL_TOKENS):
        return "intel"
    return "other"


# ---------------------------------------------------------------------------
# DeviceManager
# ---------------------------------------------------------------------------


@dataclass
class DeviceInfo:
    """Información de un dispositivo de audio con clasificación."""

    index: int
    stable_id: str
    name: str
    hostapi: int
    hostapi_name: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: float
    kind: str = ""  # 'aver' | 'intel' | 'other' | '' (para salidas)

    @property
    def is_input(self) -> bool:
        return self.max_input_channels > 0

    @property
    def is_output(self) -> bool:
        return self.max_output_channels > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "stable_id": self.stable_id,
            "name": self.name,
            "hostapi": self.hostapi,
            "hostapi_name": self.hostapi_name,
            "max_input_channels": self.max_input_channels,
            "max_output_channels": self.max_output_channels,
            "default_samplerate": self.default_samplerate,
            "kind": self.kind,
            "is_input": self.is_input,
            "is_output": self.is_output,
        }


class DeviceManager:
    """Gestión de dispositivos: listado, resolución y selección de micrófono.

    La selección del micrófono es INDEPENDIENTE de la salida. La salida
    sigue el dispositivo predeterminado de Windows (ver ``DeviceWatcher``).
    """

    def __init__(self, audio: AudioManager | None = None) -> None:
        self._audio = audio

    # -- listado ---------------------------------------------------------

    def list_devices(self) -> list[DeviceInfo]:
        """Enumera todos los dispositivos con clasificación de micrófono."""
        try:
            raw = AudioManager.list_devices()
        except Exception:  # noqa: BLE001
            return []
        out: list[DeviceInfo] = []
        for d in raw:
            kind = classify_mic(d.name) if d.max_input_channels > 0 else ""
            out.append(
                DeviceInfo(
                    index=d.index,
                    stable_id=d.stable_id,
                    name=d.name,
                    hostapi=d.hostapi,
                    hostapi_name=d.hostapi_name,
                    max_input_channels=d.max_input_channels,
                    max_output_channels=d.max_output_channels,
                    default_samplerate=d.default_samplerate,
                    kind=kind,
                )
            )
        return out

    def input_devices(self) -> list[DeviceInfo]:
        return [d for d in self.list_devices() if d.is_input]

    def output_devices(self) -> list[DeviceInfo]:
        return [d for d in self.list_devices() if d.is_output]

    # -- resolución ------------------------------------------------------

    def resolve(self, stable_id: str) -> int | None:
        """Resuelve un stable_id al índice actual (None si no existe)."""
        if not stable_id:
            return None
        for d in self.list_devices():
            if d.stable_id == stable_id:
                return d.index
        return None

    def find_by_kind(self, kind: str, direction: str = "input") -> DeviceInfo | None:
        """Primer dispositivo del `kind` ('aver'|'intel') en la dirección."""
        pool = self.input_devices() if direction == "input" else self.output_devices()
        for d in pool:
            if d.kind == kind:
                return d
        return None

    # -- predeterminados de Windows --------------------------------------

    def default_input_index(self) -> int | None:
        try:
            return AudioManager.default_input_device()
        except Exception:  # noqa: BLE001
            return None

    def default_output_index(self) -> int | None:
        try:
            return AudioManager.default_output_device()
        except Exception:  # noqa: BLE001
            return None

    def default_output_stable_id(self) -> str | None:
        idx = self.default_output_index()
        if idx is None:
            return None
        for d in self.list_devices():
            if d.index == idx:
                return d.stable_id
        return None

    def default_input_stable_id(self) -> str | None:
        idx = self.default_input_index()
        if idx is None:
            return None
        for d in self.list_devices():
            if d.index == idx:
                return d.stable_id
        return None

    # -- selección de micrófono ------------------------------------------

    def select_input(
        self,
        preference: str = "auto",
        manual_stable_id: str | None = None,
    ) -> tuple[int | None, str, str | None]:
        """Selecciona el micrófono según la preferencia.

        ``preference``:
          - 'manual': usa ``manual_stable_id`` (si existe).
          - 'aver': prefiere AVerMedia; si no está, cae a 'auto'.
          - 'intel': prefiere Intel/Realtek; si no está, cae a 'auto'.
          - 'auto': predeterminado del sistema, luego entradas compatibles
            según host API; NUNCA favorece una marca.
          - 'system': usa el predeterminado de Windows.

        Devuelve (index, mode_used, stable_id). ``mode_used`` es el modo
        efectivo ('manual'|'aver'|'intel'|'auto'|'system'|'fallback').
        """
        devices = self.input_devices()
        if not devices:
            return None, "none", None

        # Manual explícito.
        if preference == "manual" and manual_stable_id:
            idx = self.resolve(manual_stable_id)
            if idx is not None:
                return idx, "manual", manual_stable_id
            # Dispositivo manual no disponible -> fallback a auto.
            preference = "auto"

        if preference == "system":
            idx = self.default_input_index()
            if idx is not None:
                sid = next((d.stable_id for d in devices if d.index == idx), None)
                return idx, "system", sid
            preference = "auto"

        if preference == "aver":
            # MARK 7.10.3-C1.1: preferir WASAPI para AVerMedia.
            aver_devices = [d for d in devices if d.kind == "aver"]
            wasapi_aver = [d for d in aver_devices if "WASAPI" in d.hostapi_name]
            if wasapi_aver:
                # Preferir el de mayor frecuencia de muestreo.
                best = max(wasapi_aver, key=lambda d: d.default_samplerate)
                return best.index, "aver", best.stable_id
            if aver_devices:
                return aver_devices[0].index, "aver", aver_devices[0].stable_id
            preference = "auto"

        if preference == "intel":
            d = self.find_by_kind("intel", "input")
            if d is not None:
                return d.index, "intel", d.stable_id
            preference = "auto"

        # auto: orden genérico y agnóstico al fabricante.
        # El predeterminado del SO es la intención primaria del usuario.
        # WASAPI/CoreAudio/ALSA/PulseAudio se priorizan respecto a
        # compatibilidad legacy solo cuando falta el default.
        ordered = self.input_candidates()
        if ordered:
            d = ordered[0]
            return d.index, "auto", d.stable_id
        return None, "none", None

    def input_candidates(self) -> list[DeviceInfo]:
        """Ordena entradas SIN depender de fabricantes ni índices fijos.

        El dispositivo predeterminado es primero. En los demás se priorizan
        API nativas y entradas de micrófono sobre mapeadores genéricos.
        El orden es determinista y sirve para recuperación acotada cuando
        PortAudio no puede abrir una entrada. NO prueba acústica ni habla.
        """
        inputs = self.input_devices()
        default = self.default_input_index()
        apis = ("wasapi", "core audio", "coreaudio", "alsa", "pulse", "pipewire",
                "directsound", "mme", "wdm-ks")
        def key(d: DeviceInfo) -> tuple[int, int, int, int]:
            api = d.hostapi_name.casefold()
            api_rank = next((i for i, name in enumerate(apis) if name in api), len(apis))
            # Mappers, loopbacks y nombres sintéticos después de entradas
            # con etiquetas genéricas de micrófono (sin asumir fabricante).
            name = d.name.casefold()
            mic = any(word in name for word in
                      ("mic", "micro", "input", "entrada", "capture", "captura"))
            pseudo = any(word in name for word in ("mapper", "asignador", "primary sound"))
            return (0 if d.index == default else 1, 1 if pseudo else 0,
                    0 if mic else 1, api_rank)
        return sorted(inputs, key=key)

    # -- selección de salida ---------------------------------------------

    def select_output(
        self,
        preference: str = "auto",
        manual_stable_id: str | None = None,
    ) -> tuple[int | None, str, str | None]:
        """Selecciona el dispositivo de salida según la preferencia.

        ``preference``:
          - 'manual': usa ``manual_stable_id`` (si existe).
          - 'system': usa el predeterminado de Windows.
          - 'auto': prefiere WASAPI + Realtek/Speaker, excluye NVIDIA/AVerMedia.

        Devuelve (index, mode_used, stable_id). ``mode_used`` es el modo
        efectivo ('manual'|'system'|'auto'|'fallback').
        """
        devices = self.output_devices()
        if not devices:
            return None, "none", None

        # Manual explícito.
        if preference == "manual" and manual_stable_id:
            idx = self.resolve(manual_stable_id)
            if idx is not None:
                return idx, "manual", manual_stable_id
            # Dispositivo manual no disponible -> fallback a auto.
            preference = "auto"

        if preference == "system":
            idx = self.default_output_index()
            if idx is not None:
                sid = next((d.stable_id for d in devices if d.index == idx), None)
                return idx, "system", sid
            preference = "auto"

        # auto: preferir WASAPI + Realtek/Speaker, excluir NVIDIA/AVerMedia.
        # MARK 7.10.3-C1.1: selección explícita de dispositivo deseado.
        wasapi_devices = [d for d in devices if "WASAPI" in d.hostapi_name]
        
        # Excluir dispositivos no deseados.
        bad_patterns = ("hdmi", "nvidia", "digital", "spdif", "monitor", "aver", "am310")
        good_patterns = ("speaker", "realtek", "headphone", "auricular", "altavoz")
        
        # Filtrar WASAPI primero.
        candidates = [
            d for d in wasapi_devices
            if not any(b in d.name.lower() for b in bad_patterns)
        ]
        
        # Preferir dispositivos con nombres "buenos".
        preferred = [
            d for d in candidates
            if any(g in d.name.lower() for g in good_patterns)
        ]
        
        pool = preferred or candidates
        
        if pool:
            # Preferir el de mayor frecuencia de muestreo (WASAPI suele ir último).
            best = max(pool, key=lambda d: d.default_samplerate)
            return best.index, "auto", best.stable_id
        
        # Fallback: cualquier salida WASAPI que no sea NVIDIA/AVerMedia.
        fallback = [
            d for d in wasapi_devices
            if not any(b in d.name.lower() for b in bad_patterns)
        ]
        if fallback:
            best = max(fallback, key=lambda d: d.default_samplerate)
            return best.index, "auto", best.stable_id
        
        # Último recurso: predeterminado de Windows.
        idx = self.default_output_index()
        if idx is not None:
            sid = next((d.stable_id for d in devices if d.index == idx), None)
            return idx, "auto", sid
        
        return devices[0].index, "auto", devices[0].stable_id


# ---------------------------------------------------------------------------
# DeviceWatcher — detección de cambios de dispositivos Windows
# ---------------------------------------------------------------------------


@dataclass
class DeviceEvent:
    """Evento de cambio de dispositivo."""

    kind: str  # 'output_default_changed' | 'input_default_changed' |
    #          'device_added' | 'device_removed' | 'poll_output_changed'
    stable_id: str | None = None
    index: int | None = None
    name: str = ""
    ts: float = field(default_factory=time.monotonic)


class DeviceWatcher:
    """Vigila cambios del dispositivo predeterminado de Windows y de la
    lista de dispositivos.

    MARK 7.6:
    - Las notificaciones nativas (pycaw ``IMMNotificationClient``) y el
      sondeo de respaldo alimentan una COLA de despacho; un único hilo
      (``_dispatcher``) procesa los eventos y notifica a los listeners.
      Así los callbacks COM son ligeros (no tocan streams de audio) y las
      transiciones se ejecutan en un contexto controlado y serializado.
    - Deduplicación compartida nativo+sondeo: ambos actualizan el mismo
      estado ``_last_*``; un cambio real se emite una sola vez.
    - Filtrado de roles: solo ``eConsole`` y ``eMultimedia`` provocan
      transición; ``eCommunications`` se ignora (JARVIS no lo usa).
    - Ciclo de vida COM: ``CoInitialize``/``CoUninitialize`` balanceados.
    - Si las notificaciones nativas fallan, ``_native_active`` pasa a False
      y el sondeo (health-check) sigue detectando cambios.
    """

    # Roles de Windows que JARVIS tiene en cuenta (ERole: eConsole=0,
    # eMultimedia=1, eCommunications=2). eCommunications se descarta: no es
    # el dispositivo que PortAudio/WASAPI usa por defecto.
    _ALLOWED_ROLES = frozenset({0, 1})

    def __init__(
        self,
        device_manager: DeviceManager | None = None,
        poll_interval_s: float = 1.0,
    ) -> None:
        self._dm = device_manager or DeviceManager()
        self._poll_interval = float(poll_interval_s)
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[DeviceEvent], None]] = []
        self._stop = threading.Event()
        self._native_client: Any = None
        self._native_enum: Any = None
        self._native_active = False
        self._com_initialized = False
        # Cola de despacho + hilo dedicado (las transiciones se procesan
        # aquí, no en el hilo COM ni en el hilo de sondeo).
        self._event_queue: "queue.Queue[DeviceEvent]" = queue.Queue(maxsize=512)
        self._dispatcher: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None
        # Estado de dedup compartido (nativo + sondeo).
        self._state_lock = threading.Lock()
        self._last_output_stable: str | None = None
        self._last_input_stable: str | None = None
        self._last_device_keys: set[str] | None = None

    # -- callbacks -------------------------------------------------------

    def add_listener(self, callback: Callable[[DeviceEvent], None]) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def remove_listener(self, callback: Callable[[DeviceEvent], None]) -> None:
        with self._lock:
            try:
                self._callbacks.remove(callback)
            except ValueError:
                pass

    # -- despacho --------------------------------------------------------

    def _enqueue(self, event: DeviceEvent) -> None:
        """Encola un evento para el hilo despachador (no bloquea)."""
        try:
            self._event_queue.put_nowait(event)
        except queue.Full:
            # Descartar el más antiguo para no bloquear el callback COM.
            try:
                self._event_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._event_queue.put_nowait(event)
            except queue.Full:
                pass

    def _dispatch_loop(self) -> None:
        """Hilo despachador: procesa la cola y notifica a los listeners.

        Es el ÚNICO lugar donde se invocan los callbacks de los listeners,
        por lo que las transiciones de dispositivo se ejecutan en un
        contexto controlado y serializado (no en el hilo COM ni en el de
        sondeo).
        """
        while not self._stop.is_set():
            try:
                event = self._event_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            self._emit_to_listeners(event)

    def _emit_to_listeners(self, event: DeviceEvent) -> None:
        with self._lock:
            cbs = list(self._callbacks)
        for cb in cbs:
            try:
                cb(event)
            except Exception:  # noqa: BLE001 - un callback no mata el watcher
                pass

    # -- ciclo de vida ---------------------------------------------------

    def _init_state(self) -> None:
        """Inicializa el estado de dedup sin emitir eventos."""
        with self._state_lock:
            try:
                self._last_output_stable = self._dm.default_output_stable_id()
            except Exception:  # noqa: BLE001
                self._last_output_stable = None
            try:
                self._last_input_stable = self._dm.default_input_stable_id()
            except Exception:  # noqa: BLE001
                self._last_input_stable = None
            try:
                self._last_device_keys = {
                    d.stable_id for d in self._dm.list_devices()
                }
            except Exception:  # noqa: BLE001
                self._last_device_keys = None

    def start(self) -> None:
        if self._poll_thread is not None and self._poll_thread.is_alive():
            return
        self._stop.clear()
        self._init_state()
        # Intentar notificaciones nativas.
        self._try_start_native()
        self._dispatcher = threading.Thread(
            target=self._dispatch_loop, name="jarvis-device-dispatch", daemon=True
        )
        self._dispatcher.start()
        self._poll_thread = threading.Thread(
            target=self._run, name="jarvis-device-watcher", daemon=True
        )
        self._poll_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._try_stop_native()
        for t in (self._dispatcher, self._poll_thread):
            if t is not None:
                t.join(timeout=2.0)
        self._dispatcher = None
        self._poll_thread = None

    @property
    def native_active(self) -> bool:
        return self._native_active

    # -- nativo (pycaw) --------------------------------------------------

    def _try_start_native(self) -> None:
        try:
            import comtypes  # noqa: PLC0415
            comtypes.CoInitialize()
            self._com_initialized = True
            from pycaw.pycaw import AudioUtilities  # noqa: PLC0415
            from pycaw.callbacks import MMNotificationClient  # noqa: PLC0415

            watcher = self

            class _Client(MMNotificationClient):
                def on_default_device_changed(
                    self, flow, flow_id, role, role_id, dev_id
                ):  # noqa: ANN001
                    # flow: 'eRender' | 'eCapture'; role: 'eConsole' | ...
                    # MARK 7.6: callback COM LIGERO — solo filtra rol y
                    # encola; no toca streams de audio ni PortAudio pesado.
                    try:
                        watcher._on_native_default(flow, role, dev_id)
                    except Exception:  # noqa: BLE001
                        watcher._native_failed()

                def on_device_added(self, dev_id):  # noqa: ANN001
                    try:
                        watcher._on_native_list_change("added", dev_id)
                    except Exception:  # noqa: BLE001
                        watcher._native_failed()

                def on_device_removed(self, dev_id):  # noqa: ANN001
                    try:
                        watcher._on_native_list_change("removed", dev_id)
                    except Exception:  # noqa: BLE001
                        watcher._native_failed()

            client = _Client()
            enum = AudioUtilities.GetDeviceEnumerator()
            enum.RegisterEndpointNotificationCallback(client)
            self._native_client = client
            self._native_enum = enum
            self._native_active = True
        except Exception:  # noqa: BLE001 - pycaw no disponible -> sondeo
            self._native_active = False
            self._native_client = None
            self._native_enum = None
            # MARK 7.7: si CoInitialize tuvo éxito pero falló pycaw o el
            # enumerador, balancear con CoUninitialize para no fuger COM.
            if self._com_initialized:
                try:
                    import comtypes  # noqa: PLC0415
                    comtypes.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass
                self._com_initialized = False

    def _try_stop_native(self) -> None:
        try:
            if self._native_enum is not None and self._native_client is not None:
                self._native_enum.UnregisterEndpointNotificationCallback(
                    self._native_client
                )
        except Exception:  # noqa: BLE001
            pass
        self._native_client = None
        self._native_enum = None
        self._native_active = False
        # MARK 7.6: balancear CoInitialize con CoUninitialize.
        if self._com_initialized:
            try:
                import comtypes  # noqa: PLC0415
                comtypes.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
            self._com_initialized = False

    def _native_failed(self) -> None:
        """Fallo detectado en el callback COM: desactivar nativo.

        El sondeo (health-check) sigue cubriendo la detección. No deja
        ``watcher_native=True`` cuando el mecanismo nativo falló.
        """
        self._native_active = False

    @staticmethod
    def _role_allows(role: Any) -> bool:
        """Filtra roles de Windows. Solo eConsole/eMultimedia provocan
        transición; eCommunications se ignora (JARVIS no lo usa).

        Acepta rol como entero ERole (0/1/2) o como cadena ('eConsole',
        'eCommunications', ...). Ante un rol desconocido, acepta por
        defecto para no perder cambios reales.
        """
        s = str(role).lower()
        if "communication" in s:
            return False
        try:
            r = int(role)  # type: ignore[arg-type]
            return r in DeviceWatcher._ALLOWED_ROLES
        except (TypeError, ValueError):
            return True

    def _on_native_default(self, flow: str, role: Any, dev_id: str) -> None:
        """Callback nativo de cambio de dispositivo predeterminado.

        MARK 7.6: filtra el rol y resuelve el predeterminado ACTUAL vía
        PortAudio (que refleja el default de Windows), luego deduplica con
        el estado compartido. No emite directamente: encola.
        """
        if not self._role_allows(role):
            return
        kind = (
            "output_default_changed"
            if flow == "eRender"
            else "input_default_changed"
        )
        # Resolver el predeterminado actual (PortAudio refleja Windows).
        try:
            if kind == "output_default_changed":
                sid = self._dm.default_output_stable_id()
            else:
                sid = self._dm.default_input_stable_id()
        except Exception:  # noqa: BLE001
            sid = None
        self._note_default_changed(kind, sid)

    def _on_native_list_change(self, change: str, dev_id: str) -> None:
        # MARK 7.7: deduplicar con el sondeo. En lugar de encolar el
        # dev_id crudo de Windows, se re-enumeran los dispositivos y se
        # diffs sobre el estado compartido _last_device_keys, de modo que
        # nativo y sondeo emitan una sola vez el mismo cambio real.
        try:
            devices = self._dm.list_devices()
        except Exception:  # noqa: BLE001
            devices = []
        self._note_device_list_change(devices)

    def _note_device_list_change(self, devices: list) -> None:
        """Detecta altas/bajas de dispositivos y encola eventos deduplicados.

        Compartido por nativo y sondeo: ambos actualizan ``_last_device_keys``,
        por lo que un mismo cambio de lista se emite una sola vez. Los
        cambios sucesivos legítimos (cada nuevo conjunto difiere del anterior)
        sí se emiten.
        """
        keys = {d.stable_id for d in devices}
        with self._state_lock:
            last_keys = self._last_device_keys
            if last_keys is not None and keys != last_keys:
                added = keys - last_keys
                removed = last_keys - keys
                self._last_device_keys = keys
            else:
                added = set()
                removed = set()
        for sid in added:
            self._enqueue(DeviceEvent(kind="device_added", stable_id=sid))
        for sid in removed:
            self._enqueue(DeviceEvent(kind="device_removed", stable_id=sid))

    def _note_default_changed(
        self,
        kind: str,
        stable_id: str | None,
        index: int | None = None,
        name: str = "",
    ) -> None:
        """Deduplica un cambio de predeterminado y encola si es real.

        Compartido por nativo y sondeo: ambos actualizan el mismo estado
        ``_last_*``, por lo que un único cambio de Windows se emite una
        sola vez aunque lo detecten ambos mecanismos.
        """
        with self._state_lock:
            if kind == "output_default_changed":
                if stable_id == self._last_output_stable:
                    return
                self._last_output_stable = stable_id
            elif kind == "input_default_changed":
                if stable_id == self._last_input_stable:
                    return
                self._last_input_stable = stable_id
            else:
                return
        self._enqueue(
            DeviceEvent(kind=kind, stable_id=stable_id, index=index, name=name)
        )

    # -- sondeo (fallback / health-check) --------------------------------

    def _effective_poll_interval(self) -> float:
        """Intervalo de sondeo efectivo.

        Con nativo activo, el sondeo actúa como health-check a un ritmo
        más lento (justificación: las notificaciones COM pueden dejar de
        llegar en silencio; el sondeo garantiza que un cambio real no se
        pierda). Sin nativo, intervalo completo.
        """
        if self._native_active:
            return self._poll_interval * 3.0
        return self._poll_interval

    def _run(self) -> None:
        # El estado inicial ya se fijó en start() (_init_state).
        while not self._stop.is_set():
            try:
                self._poll_once()
            except Exception:  # noqa: BLE001 - el watcher nunca muere
                pass
            self._stop.wait(self._effective_poll_interval())

    def _poll_once(self) -> None:
        # Una sola enumeración de dispositivos por ciclo.
        try:
            devices = self._dm.list_devices()
        except Exception:  # noqa: BLE001
            devices = []
        # Salida predeterminada.
        try:
            out_idx = self._dm.default_output_index()
        except Exception:  # noqa: BLE001
            out_idx = None
        out_sid: str | None = None
        out_name = ""
        for d in devices:
            if d.index == out_idx:
                out_sid = d.stable_id
                out_name = d.name
                break
        self._note_default_changed(
            "output_default_changed", out_sid, out_idx, out_name
        )
        # Entrada predeterminada.
        try:
            in_idx = self._dm.default_input_index()
        except Exception:  # noqa: BLE001
            in_idx = None
        in_sid: str | None = None
        for d in devices:
            if d.index == in_idx:
                in_sid = d.stable_id
                break
        self._note_default_changed("input_default_changed", in_sid, in_idx)
        # Cambio en la lista de dispositivos (conexión/desconexión).
        # MARK 7.7: delegar en el helper compartido con el nativo.
        self._note_device_list_change(devices)
