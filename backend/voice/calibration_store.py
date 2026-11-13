"""Almacenamiento persistente de calibraciones AEC3 por combinación de
dispositivos (MARK 7.5).

Cada calibración se identifica por la COMBINACIÓN de:
- micrófono (stable_id)
- salida (stable_id)
- frecuencia de muestreo
- host API de entrada y salida

No se indexa por el índice numérico de PortAudio (cambia al reconectar
hardware). El stable_id es ``hostapi_name|name``.

Esquema versionado con migración. Persistido en
``data/aec3_calibrations.json``.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

# MARK 7.6: límites de validación de perfiles de calibración.
#
# ``aec3_delay_ms`` representa la latencia total altavoz->micrófono
# (buffer de dispositivo + retardo acústico). El script de calibración
# busca retardos hasta ``max_lag_s=0.3`` (300 ms); se admite un margen
# hasta 500 ms. Por debajo de 1 ms no es una calibración realista.
MIN_DELAY_MS = 1.0
MAX_DELAY_MS = 500.0
# El motor AEC3 (WebRTC) opera a 16 kHz en este sistema (FRAME=160 fijo).
AEC3_VALID_SAMPLE_RATES = frozenset({16000})

# MARK 7.9: estados de preparación de un perfil para producción.
# Un perfil solo es aplicable si separation_reliable=True Y los campos
# necesarios están presentes y son válidos.
PROFILE_STATE_PENDING = "pending"       # medición incompleta o no fiable
PROFILE_STATE_STRUCTURAL = "structural" # estructuralmente válido pero sin separación fiable
PROFILE_STATE_READY = "ready"           # listo para producción


def _is_finite_number(value: Any) -> bool:
    """True si ``value`` es un número real finito (no NaN ni infinito)."""
    import math

    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


@dataclass
class CalibrationProfile:
    """Perfil de calibración AEC3 para una combinación de dispositivos.

    MARK 7.9: Separación de conceptos de retardo:
    - ``aec3_delay_ms``: retardo total observado altavoz->micrófono
      (legacy, se mantiene por compatibilidad). En perfiles nuevos
      equivale a ``total_observed_ms``.
    - ``total_observed_ms``: retardo total medido por correlación cruzada.
    - ``aec3_alignment_delay_ms``: retardo para alinear far-end con
      near-end en ``FarEndBuffer`` (puede diferir del total si hay
      compensación de buffer de salida).
    - ``stream_delay_ms``: pista de latencia de buffer para
      ``AudioProcessor`` (WebRTC AEC3). None si no se pudo determinar.
    - ``separation_reliable``: True solo si ClockMapper validó los relojes.
    - ``timestamp_alignment_valid``: se mapearon ADC/DAC a monotonic por stream.
    - ``callback_continuity_valid``: no hubo gaps ni flags de PortAudio.
    """

    combination_id: str
    mic_stable_id: str
    out_stable_id: str
    sample_rate: int
    hostapi_in: str
    hostapi_out: str
    aec3_delay_ms: float
    confidence: float = 0.0
    calibrated_at: float = field(default_factory=time.time)
    valid: bool = True
    source: str = "calibrate_aec3"  # origen de la medición
    notes: str = ""
    # MARK 7.9: campos de separación de retardos (None = desconocido).
    total_observed_ms: float | None = None
    aec3_alignment_delay_ms: float | None = None
    # MARK 7.9.3: stream_delay_ms debe ser int (contrato pywebrtc-audio 0.2.0).
    # None = no medido (WebRTC estima internamente). No se aceptan floats.
    stream_delay_ms: int | None = None
    separation_reliable: bool = False
    # Nuevas garantías explícitas: los perfiles v2 antiguos quedan pendientes
    # hasta recalibrar con timestamps ADC/DAC alineados y callbacks continuos.
    timestamp_alignment_valid: bool = False
    callback_continuity_valid: bool = False
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CalibrationProfile":
        # MARK 7.9: migración de perfiles antiguos (schema_version=1 o
        # ausente). Los campos nuevos quedan en None/False para indicar
        # "desconocido", nunca se inventan valores.
        return cls(
            combination_id=data.get("combination_id", ""),
            mic_stable_id=data.get("mic_stable_id", ""),
            out_stable_id=data.get("out_stable_id", ""),
            sample_rate=int(data.get("sample_rate", 16000)),
            hostapi_in=data.get("hostapi_in", ""),
            hostapi_out=data.get("hostapi_out", ""),
            aec3_delay_ms=float(data.get("aec3_delay_ms", 40.0)),
            confidence=float(data.get("confidence", 0.0)),
            calibrated_at=float(data.get("calibrated_at", time.time())),
            valid=bool(data.get("valid", True)),
            source=data.get("source", "calibrate_aec3"),
            notes=data.get("notes", ""),
            total_observed_ms=(
                float(data["total_observed_ms"])
                if data.get("total_observed_ms") is not None
                else None
            ),
            aec3_alignment_delay_ms=(
                float(data["aec3_alignment_delay_ms"])
                if data.get("aec3_alignment_delay_ms") is not None
                else None
            ),
            stream_delay_ms=(
                int(data["stream_delay_ms"])
                if data.get("stream_delay_ms") is not None
                and isinstance(data["stream_delay_ms"], int)
                and not isinstance(data["stream_delay_ms"], bool)
                else None
            ),
            separation_reliable=bool(data.get("separation_reliable", False)),
            timestamp_alignment_valid=bool(data.get("timestamp_alignment_valid", False)),
            callback_continuity_valid=bool(data.get("callback_continuity_valid", False)),
            schema_version=int(data.get("schema_version", 1)),
        )

    def validate(self) -> list[str]:
        """Devuelve la lista de errores de validación (vacía = válido).

        MARK 7.6: validación estricta de rangos y campos obligatorios.
        No modifica el perfil; solo reporta.
        """
        errors: list[str] = []
        if not self.combination_id:
            errors.append("combination_id vacío")
        if not self.mic_stable_id:
            errors.append("mic_stable_id vacío")
        if not self.out_stable_id:
            errors.append("out_stable_id vacío")
        # Retardo: finito, positivo y dentro del rango técnico.
        if not _is_finite_number(self.aec3_delay_ms):
            errors.append(f"aec3_delay_ms no finito: {self.aec3_delay_ms!r}")
        else:
            d = float(self.aec3_delay_ms)
            if d < MIN_DELAY_MS:
                errors.append(f"aec3_delay_ms {d} < {MIN_DELAY_MS} ms")
            elif d > MAX_DELAY_MS:
                errors.append(f"aec3_delay_ms {d} > {MAX_DELAY_MS} ms")
        # Confianza: finita y en [0, 1].
        if not _is_finite_number(self.confidence):
            errors.append(f"confidence no finita: {self.confidence!r}")
        else:
            c = float(self.confidence)
            if c < 0.0 or c > 1.0:
                errors.append(f"confidence {c} fuera de [0, 1]")
        # Sample rate: entero positivo admitido por el motor AEC3.
        if not isinstance(self.sample_rate, int) or isinstance(self.sample_rate, bool):
            errors.append(f"sample_rate no entero: {self.sample_rate!r}")
        elif self.sample_rate not in AEC3_VALID_SAMPLE_RATES:
            errors.append(
                f"sample_rate {self.sample_rate} no admitido por AEC3 "
                f"(válidos: {sorted(AEC3_VALID_SAMPLE_RATES)})"
            )
        # MARK 7.9.3: stream_delay_ms debe ser int >= 0 (contrato AudioProcessor).
        if self.stream_delay_ms is not None:
            if not isinstance(self.stream_delay_ms, int) or isinstance(self.stream_delay_ms, bool):
                errors.append(f"stream_delay_ms debe ser int, no {type(self.stream_delay_ms).__name__}")
            elif self.stream_delay_ms < 0:
                errors.append(f"stream_delay_ms no puede ser negativo: {self.stream_delay_ms}")
        # MARK 7.9: validar campos de separación float si están presentes.
        # None es válido (desconocido); si hay valor, debe ser finito y en rango.
        for field_name, value in [
            ("total_observed_ms", self.total_observed_ms),
            ("aec3_alignment_delay_ms", self.aec3_alignment_delay_ms),
        ]:
            if value is not None:
                if not _is_finite_number(value):
                    errors.append(f"{field_name} no finito: {value!r}")
                else:
                    v = float(value)
                    if v < MIN_DELAY_MS or v > MAX_DELAY_MS:
                        errors.append(
                            f"{field_name} {v} fuera de rango "
                            f"[{MIN_DELAY_MS}, {MAX_DELAY_MS}] ms"
                        )
        return errors

    def is_valid(self) -> bool:
        """True si el perfil pasa la validación estricta y está marcado válido."""
        return self.valid and not self.validate()

    def profile_state(self) -> str:
        """Estado de preparación para producción (MARK 7.9).

        - ``pending``: perfil antiguo (schema_version < 2). NO aplicable.
        - ``structural``: falta prueba de separación, alineación ADC/DAC
          o continuidad de callbacks. NO aplicable en producción.
        - ``ready``: separation_reliable=True y campos necesarios presentes.
          Aplicable en producción.
        """
        if not self.is_valid():
            return PROFILE_STATE_PENDING
        if self.schema_version < 2:
            return PROFILE_STATE_PENDING
        if not self.separation_reliable:
            return PROFILE_STATE_STRUCTURAL
        # Desde MARK 7.11, un perfil debe demostrar alineación de los
        # orígenes ADC/DAC y continuidad callback por callback. Los perfiles
        # anteriores no contienen estas pruebas y quedan pendientes.
        if not self.timestamp_alignment_valid or not self.callback_continuity_valid:
            return PROFILE_STATE_STRUCTURAL
        # Verificar que los campos críticos están presentes.
        if self.total_observed_ms is None:
            return PROFILE_STATE_STRUCTURAL
        if self.aec3_alignment_delay_ms is None:
            return PROFILE_STATE_STRUCTURAL
        # stream_delay_ms puede ser None (WebRTC estima internamente).
        return PROFILE_STATE_READY


def combination_id(
    mic_stable_id: str,
    out_stable_id: str,
    sample_rate: int,
    hostapi_in: str = "",
    hostapi_out: str = "",
) -> str:
    """Identificador estable de la combinación mic+salida.

    Hash corto y determinista de los componentes. No usa índices
    numéricos de PortAudio.
    """
    key = "|".join(
        [
            mic_stable_id or "?",
            out_stable_id or "?",
            str(sample_rate),
            hostapi_in or "?",
            hostapi_out or "?",
        ]
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


class CalibrationStore:
    """Persistencia de perfiles de calibración AEC3.

    Thread-safe (lock simple). Best-effort: si el archivo está corrupto,
    arranca vacío y lo regenera.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        if path is None:
            path = (
                Path(__file__).resolve().parents[2]
                / "data"
                / "aec3_calibrations.json"
            )
        self._path = Path(path)
        self._lock = __import__("threading").Lock()
        self._profiles: dict[str, CalibrationProfile] = {}
        self._load()

    # -- persistencia ----------------------------------------------------

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - archivo ausente/corrupto
            self._profiles = {}
            return
        version = data.get("schema_version", 0)
        # MARK 7.9: aceptar v1 y v2. v1 se migra a v2 con campos nuevos
        # en None/False (desconocido, nunca inventado).
        if version not in (1, SCHEMA_VERSION):
            self._profiles = {}
            return
        raw = data.get("profiles", {})
        self._profiles = {}
        for cid, pdata in raw.items():
            try:
                p = CalibrationProfile.from_dict(pdata)
            except Exception:  # noqa: BLE001
                continue
            # MARK 7.6: validar rangos al cargar. Un perfil inválido NO se
            # borra (decisión explícita: se conserva para diagnóstico) pero
            # se marca inválido para que nunca se aplique.
            errors = p.validate()
            if errors:
                p.valid = False
                p.notes = (p.notes + " | invalid: " + "; ".join(errors)).strip(" |")
            # MARK 7.9: perfiles v1 se marcan como pending (no aplicables).
            if p.schema_version < SCHEMA_VERSION:
                p.notes = (p.notes + " | migrated_from_v1").strip(" |")
            self._profiles[cid] = p

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": SCHEMA_VERSION,
                "profiles": {cid: p.to_dict() for cid, p in self._profiles.items()},
            }
            self._path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001 - persistencia best-effort
            pass

    # -- API -------------------------------------------------------------

    def get(self, cid: str) -> CalibrationProfile | None:
        with self._lock:
            p = self._profiles.get(cid)
            # MARK 7.9: solo se devuelve si está listo para producción
            # (profile_state == 'ready'). Un perfil estructuralmente válido
            # pero sin separación fiable NO se aplica.
            if p is None:
                return None
            return p if p.profile_state() == PROFILE_STATE_READY else None

    def get_any(self, cid: str) -> CalibrationProfile | None:
        """Devuelve el perfil aunque esté inválido (para diagnóstico)."""
        with self._lock:
            return self._profiles.get(cid)

    def put(self, profile: CalibrationProfile) -> None:
        # MARK 7.6: validar antes de almacenar. Un perfil inválido se
        # conserva (no se borra) pero marcado inválido para diagnóstico.
        errors = profile.validate()
        if errors:
            profile.valid = False
            profile.notes = (
                profile.notes + " | invalid: " + "; ".join(errors)
            ).strip(" |")
        with self._lock:
            self._profiles[profile.combination_id] = profile
            self._save()

    def invalidate(self, cid: str, reason: str = "") -> None:
        with self._lock:
            p = self._profiles.get(cid)
            if p is not None:
                p.valid = False
                if reason:
                    p.notes = (p.notes + " | " + reason).strip(" |")
                self._save()

    def remove(self, cid: str) -> None:
        with self._lock:
            self._profiles.pop(cid, None)
            self._save()

    def list_profiles(self) -> list[CalibrationProfile]:
        with self._lock:
            return list(self._profiles.values())

    def find_for_devices(
        self,
        mic_stable_id: str,
        out_stable_id: str,
        sample_rate: int,
        hostapi_in: str = "",
        hostapi_out: str = "",
    ) -> CalibrationProfile | None:
        """Busca el perfil listo para producción para una combinación.

        MARK 7.9: solo devuelve perfiles con ``profile_state() == 'ready'``
        (separation_reliable=True y campos necesarios presentes).
        """
        cid = combination_id(
            mic_stable_id, out_stable_id, sample_rate, hostapi_in, hostapi_out
        )
        return self.get(cid)

    @property
    def path(self) -> Path:
        return self._path
