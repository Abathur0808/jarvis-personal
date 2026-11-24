"""Repara el JSON truncado por np.float32 tras cinco frases de JARVIS.

Uso, desde raíz del proyecto:
    python scripts/recover_biometric_float32.py
    python scripts/recover_biometric_float32.py --apply

Sin --apply solo inspecciona; nunca muestra los 192 valores del embedding.
--apply requiere cerrar antes la aplicación para evitar escrituras concurrentes.
Solo admite el patrón exacto del fallo conocido, o un JSON ya válido.
Nunca restaura PCM ni inventa una voz. Si faltan bytes del vector, aborta.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EMBEDDINGS = ROOT / "data" / "speaker_models" / "embeddings.json"
STATE = ROOT / "data" / "onboarding_state.json"
PROFILES = ROOT / "data" / "speaker_profiles" / "profiles.json"

_MISSING_FLOAT = re.compile(r'"quality_score"\s*:\s*\Z')


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Archivo JSON no contiene un objeto: {path.name}")
    return data


def inspect() -> tuple[dict[str, Any], dict[str, Any], str, bool]:
    """Devuelve (embedding data, onboarding state, speaker_id, repaired)."""
    if not EMBEDDINGS.is_file():
        raise ValueError("No existe embeddings.json; no hay un vector guardado que recuperar.")
    if not STATE.is_file():
        raise ValueError("No existe onboarding_state.json; no se puede validar la identidad.")

    state = _read_json(STATE)
    user_name = state.get("user_name")
    user_id = state.get("user_id") or "default"
    if not isinstance(user_name, str) or not user_name.strip():
        raise ValueError("No hay nombre confirmado en onboarding_state.json.")
    if not isinstance(user_id, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", user_id):
        raise ValueError("Identificador de usuario no válido.")

    speaker_id = "speaker_" + user_id
    raw = EMBEDDINGS.read_text(encoding="utf-8")
    repaired = False
    try:
        records = json.loads(raw)
    except json.JSONDecodeError:
        if not _MISSING_FLOAT.search(raw):
            raise ValueError(
                "embeddings.json está dañado de otro modo; no se modificará. "
                "Conserve el original para diagnóstico."
            ) from None
        # El error conocido ocurre cuando json.dump escribió ya todos
        # los valores del embedding (incluyendo sample_count) y llegó a
        # quality_score=np.float32. Usar 0.0 SOLO como calidad desconocida.
        records = json.loads(raw + "0.0\n  }\n}")
        repaired = True

    if not isinstance(records, dict):
        raise ValueError("La estructura de embeddings.json no es un objeto.")
    record = records.get(speaker_id)
    if not isinstance(record, dict):
        raise ValueError(
            "No se encontró el hablante del usuario actual en el JSON. "
            "No se inscribirá un perfil diferente."
        )
    samples = record.get("sample_count")
    if type(samples) is not int or samples < 5:
        raise ValueError("El vector no acredita las cinco muestras requeridas.")
    vector = record.get("embedding")
    if not isinstance(vector, list) or len(vector) != 192:
        raise ValueError(
            "El vector ECAPA no está completo (esperados 192 componentes). "
            "No se inventarán valores faltantes."
        )
    if not all(type(x) in (int, float) and math.isfinite(x) for x in vector):
        raise ValueError("El embedding contiene valores no numéricos o infinitos.")
    if not isinstance(record.get("speaker_id"), str) or record["speaker_id"] != speaker_id:
        raise ValueError("Identidad del vector no coincide con el onboarding.")
    if not isinstance(record.get("created_at"), (int, float)):
        raise ValueError("Al embedding le falta la fecha de creación.")
    if repaired:
        record["quality_score"] = 0.0
    if state.get("status") not in ("in_progress", "paused"):
        raise ValueError(
            "El onboarding no está en progreso ni pausado. "
            "No se alterará un onboarding completo o fallido sin revisión."
        )
    return records, state, speaker_id, repaired


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8",
            dir=path.parent, prefix="." + path.name + "-",
            suffix=".tmp", delete=False,
        ) as f:
            pending = Path(f.name)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, path)
        pending = None
    finally:
        if pending and pending.exists():
            pending.unlink()


def recover(*, apply: bool = False) -> str:
    embeddings, state, speaker_id, truncated = inspect()
    name = str(state["user_name"]).strip()
    samples = embeddings[speaker_id]["sample_count"]
    if not apply:
        return (
            "RECUPERABLE: " + speaker_id +
            f", muestras={samples}, vector ECAPA=192, "
            f"JSON_truncado={truncated}. "
            "No se modificó ningún archivo. "
            "Cierre JARVIS antes de usar --apply."
        )

    profiles = _read_json(PROFILES) if PROFILES.exists() else {}
    existing = profiles.get(speaker_id)
    if existing is not None and not isinstance(existing, dict):
        raise ValueError("El perfil existente tiene formato inválido.")
    now = time.time()
    for ident, p in profiles.items():
        if isinstance(p, dict) and ident != speaker_id and p.get("is_primary"):
            p["is_primary"] = False
            p["updated_at"] = now
    if existing is None:
        profiles[speaker_id] = {
            "speaker_id": speaker_id,
            "name": name,
            "created_at": now,
            "updated_at": now,
            "is_primary": True,
            "is_authorized": True,
            "metadata": {"recovered_after_float32_json_failure": True},
        }
    else:
        existing["name"] = name
        existing["is_primary"] = True
        existing["updated_at"] = now

    state["primary_speaker_id"] = speaker_id
    registered = state.get("registered_speakers") or []
    if not isinstance(registered, list):
        raise ValueError("registered_speakers no es una lista.")
    state["registered_speakers"] = list(dict.fromkeys(registered + [speaker_id]))
    completed = state.get("completed_steps") or []
    failed = state.get("failed_steps") or []
    skipped = state.get("skipped_steps") or []
    if not all(isinstance(x, list) for x in (completed, failed, skipped)):
        raise ValueError("Las listas de progreso están dañadas.")
    if "biometric_training" not in completed:
        completed.append("biometric_training")
    state["completed_steps"] = completed
    state["failed_steps"] = [x for x in failed if x != "biometric_training"]
    state["skipped_steps"] = [x for x in skipped if x != "biometric_training"]
    state["current_step_progress"] = 100.0
    state["progress_percent"] = (len(completed) / 9) * 100
    state["last_updated"] = now
    tests = state.setdefault("test_results", {})
    if not isinstance(tests, dict):
        raise ValueError("test_results tiene formato inválido.")
    tests["biometric_training_result"] = {
        "registered": True,
        "samples": samples,
        "recovered_from_partial_json": bool(truncated),
        "quality_score_known": not truncated,
    }

    # Guardar copias exactas ANTES de cambiar algo; incluir el JSON
    # truncado original sin interpretarlo ni descartarlo.
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in (EMBEDDINGS, STATE, PROFILES):
        if path.exists():
            backup = path.with_name(path.name + f".bak-{stamp}")
            if backup.exists():
                raise FileExistsError("El respaldo ya existe: " + str(backup))
            shutil.copy2(path, backup)

    # El estado se escribe al final: solo marcar la etapa completada
    # cuando embedding y perfil ya han quedado guardados en disco.
    _atomic_json(EMBEDDINGS, embeddings)
    _atomic_json(PROFILES, profiles)
    _atomic_json(STATE, state)
    return (
        f"RECUPERACIÓN APLICADA: {samples} muestras, embedding de 192 "
        "componentes y perfil vinculados. Etapa biométrica completada. "
        "Copias .bak preservadas. No se grabó audio."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true",
        help="Reparar JSON, perfil y estado después de cerrar JARVIS",
    )
    args = parser.parse_args()
    try:
        print(recover(apply=args.apply))
        return 0
    except Exception as exc:
        print(f"RECUPERACIÓN NO APLICADA: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
