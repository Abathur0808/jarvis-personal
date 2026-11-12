# E6-M1 — Auditoría complementaria y cierre de validación

**Fecha:** 8 de noviembre de 2026 · **Tipo:** auditoría de cierre (solo lectura; sin cambios en código, BD ni voz)

---

## 1. Diferencia de recuerdos 17 → 18

**Hallazgo: no hay discrepancia real.** El backup pre-M1 y producción tienen **los mismos 18 IDs** (`IDs solo en produccion: set()`, `IDs solo en backup: set()`). La auditoría E6-1.1 contó 17 porque se realizó antes de que se creara el recuerdo 18.

**El recuerdo adicional:**

| Campo | Valor |
|---|---|
| ID | 18 |
| owner_id / scope | `default` / `private` |
| category / key | `preference` / `likes:mucho_el_humor_negro_y_como_soy_chilena_` |
| value | «mucho el humor negro y como soy chilena me gusta mucho también el chito sexual porque no te voy a mentir» |
| status / source | `pending` / `inferred` |
| source_message_id | 831 |
| created_at | `2026-11-08 20:27:52` (UTC) = **17:27 hora local** |

**Cuándo y cómo se incorporó:** el mensaje 831 del usuario (`role='user'`, `user_id='default'`, mismo texto literal) se procesó por el flujo normal de chat → `extract_candidates` → patrón `me gusta` → candidato `pending`. Ocurrió ~17 min antes del backup pre-M1 (17:44 local), por eso ya estaba en el respaldo.

**¿Legítimo o falso positivo?** **Legítimo (verdadero positivo).** El usuario declaró explícitamente una preferencia personal real. Matices: (a) el `value` es compuesto (dos preferencias en una: humor negro + chilenismos/«chito sexual»), (b) contiene contenido sexual explícito declarado por el propio usuario, (c) está `pending`, no aprobado — requiere confirmación del usuario. No se corrigió ni eliminó, conforme a lo indicado.

## 2. Validación del respaldo por restauración aislada

Copia del backup a directorio temporal (`%TEMP%\e6_restore_*\restored.db`), sin tocar `data/jarvis.db`:

| Verificación | Resultado |
|---|---|
| Apertura SQLite | OK |
| `PRAGMA integrity_check` | **ok** |
| `PRAGMA foreign_key_check` | **sin violaciones** (`[]`) |
| Conteos | messages=512, memories=18, commitments=0, kv_store=1, agent_tasks=70, profiles=19 — idénticos a producción |
| Lectura de recuerdos | 18/18 legibles |
| FTS `memories_fts` | OK (3 matches para 'memoria') |
| FTS `messages_fts` | OK (117 matches para 'jarvis') |

Copia temporal **eliminada** tras la prueba. Comandos: `shutil.copyfile` + `sqlite3.connect` + `PRAGMA` (script `e6_restore_test.py`).

## 3. Auditoría de propuestas pendientes de voz

Revisión de código (`service.py`, `conversation.py`) + prueba de extracción real:

- **Reinicio con propuesta pendiente:** `_voice_pending` es un dict **en memoria** del proceso → se pierde al reiniciar. Tras el reinicio `handle_voice_decision` devuelve `None` (no hay pendiente) → el mensaje sigue el flujo normal de chat.
- **¿Aprobación accidental tras reinicio?** **No.** Verificado: `extract_candidates('recuérdalo')`, `('sí, recuérdalo')`, `('guárdalo')` → todos `[]`. La decisión de voz solo existe si `_voice_pending` tiene entrada vigente; sin ella, «recuérdalo» no crea ni aprueba nada.
- **Propuesta persistente aprobable por UI:** el recuerdo queda `status='pending'` en SQLite → aprobable/rechazable/archivable vía endpoints `/memory/{user}/memories/{id}/approve|reject|archive` en cualquier momento.
- **TTL 180 s:** aplicado en `handle_voice_decision` y `pending_voice_proposal` (`time.time() - ts > 180` → expira y limpia). Correcto.
- **Sin persistencia adicional implementada** (fuera del alcance de esta auditoría).

## 4. Validación física de voz

**No realizada — declarado explícitamente.** No es posible para este agente hablar por el micrófono ni escuchar la salida TTS del equipo. No se sustituyó por una prueba simulada.

Lo que sí está verificado por código y tests:
- La propuesta se emite como `fragment` adicional en `chat_stream` → el TTS la pronuncia con la misma cadena Fish (sin fallback: `tts_provider: "fish"` en `voice_config.json`, `private_mode: true`).
- La decisión se resuelve en el turno de chat con `provider="memory"` (sin llamada LLM).
- 32 tests M1 cubren la lógica de decisión; la cadena de audio no fue modificada.

**Pendiente para el usuario:** prueba física real (hablar → propuesta → «claro» no aprueba → «recuérdalo» aprueba → verificar recuerdo).

## 5. Resumen exacto de pytest y evidencia del fallo preexistente

Ejecución real:

```
413 passed, 1 deselected, 7 warnings in 152.90s
```

- **413 passed** (incluye los 32 de `test_e6_m1.py`).
- **1 failed:** `tests/test_api.py::test_voice_config` — `assert data["wake_word"] == "jarvis"` pero devuelve `'yarvis'`.

**Evidencia de que es preexistente y ajeno a M1:**
- `data/voice_config.json` (preferencia persistida del usuario, ajena al código) contiene `"wake_word": "yarvis"` — el usuario lo cambió para la pronunciación chilena.
- `VoiceConfig.wake_word` por defecto es `"jarvis"` (`manager.py:51`), pero `_load_persisted` lo sobrescribe con el valor persistido.
- M1 no modificó `backend/voice/`, `backend/core/config.py`, ni `data/voice_config.json`.
- El test compara contra el default, no contra la config persistida → falla por la preferencia del usuario, no por un defecto de código introducido en M1.

No se modificó el test ni la configuración para ocultarlo.

## 6. Riesgos pendientes

- **Prueba física de voz pendiente** (sección 4): la lógica está testeada, la cadena de audio no.
- **Recuerdo 18 pendiente de decisión del usuario**: contiene contenido sexual explícito declarado; el usuario debe aprobarlo, corregirlo o rechazarlo. Si se aprueba, se recomienda dividirlo en dos preferencias.
- **`_voice_pending` volátil**: reinicio pierde la propuesta hablada (el recuerdo persiste como `pending` para UI). Aceptable en M1; persistir si se desea continuidad.
- **Recuerdos preexistentes sin clasificar** (`kind/importance/epistemic` NULL).
- **Auth de API** sigue sin implementar (D4 pendiente); backend en `127.0.0.1`.

## 7. Recomendación de cierre

**M1 puede cerrarse.** Todos los hallazgos de la auditoría están explicados: la diferencia 17→18 es un recuerdo legítimo creado antes del backup; el respaldo restaura correctamente; las propuestas de voz no se aprueban accidentalmente tras reinicio; el único fallo de pytest es preexistente y ajeno (preferencia de wake_word del usuario). La única validación pendiente es la prueba física de voz, que requiere al usuario.

**Detenido. M2 sigue sin autorización.**
