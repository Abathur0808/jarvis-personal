# E6-M1 — Auditoría: consolidación y propuesta por voz

**Fecha:** 8 de noviembre de 2026 · **Tipo:** solo investigación · **Sin modificaciones**

---

## 1. Evidencia en producción (verificada en `data/jarvis.db`)

| Hecho | Valor |
|---|---|
| Memoria 19 | `favorite:comida` = **«la sopa de la saña»** (typo), `pending`, `source_message_id=861` |
| Evento `proposed` | valor original «la sopa de lasaña», msg 859, 21:06:25 |
| Evento `consolidated` | `mismo_key_valor_distinto`, nuevo valor «la sopa de la saña», 21:42:29 |
| Evento `approved` | **no existe** |
| Msg 861 (21:42:29) | «JARVIS, quiero que recuerdes que mi comida favorita es la sopa de la **saña**.» (typo del usuario/STT) |
| Msg 865 (21:44:20) | «JARVIS, quiero que recuerdes que mi estación favorita del año es el otoño.» |
| Msg 866 (21:44:22) | LLM: «Ahora tengo dos recordatorios… tu estación favorita… es el otoño» — **alucinación**: no existe ninguna memoria de estación/otoño |
| Msg 867 (21:44:44) | «El asistente se llama JARVIS.» → tampoco generó memoria |

## 2. Causa raíz (demostrada)

### 2.1 La frase del otoño NO produjo memoria — fallo de extracción

`extract_candidates("JARVIS, quiero que recuerdes que mi estación favorita del año es el otoño.")` devuelve `[]` por **tres** motivos encadenados en `backend/memory/extractor.py`:

1. **Vía explícita no aplica** (`_EXPLICIT_RE`, l.259-263): exige que el mensaje **empiece** con `recuerda/no olvides/anota…`. El texto empieza con «JARVIS, quiero que recuerdes…» → no coincide. Además la alternancia tiene `recuerda(?:me)?` pero **no `recuerdes`** (subjuntivo).
2. **Guardas de la vía inferida no la bloquean** (correcto): no es pregunta, `_INSTRUCTION_RE` no aplica (empieza con «JARVIS,»), `_AGENT_TASK_RE` no aplica.
3. **Ningún patrón coincide** (`_PATTERNS`):
   - El patrón de favoritos (l.234) solo cubre `color|comida|música|equipo|película|libro|serie` — **«estación» no está en la lista** — y exige `favorit[oa] es` inmediato; aquí hay «favorita **del año** es» → doble fallo.
   - No existe patrón para «se llama» (msg 867 también falló).

### 2.2 La consolidación sobrescribió el pending sin aprobación

`_store_candidate` (`service.py` l.347-377): si existe recuerdo con la misma clave y **no está `approved`** (pending/conflict/rejected/superseded), hace `UPDATE` del valor en el sitio + evento `consolidated`. Es decir, **pending es mutable por diseño** («no hay dato confirmado que proteger»), pero:

- El typo «sopa de la **saña**» (msg 861) **corrompió** el valor del pending 19.
- El valor original solo sobrevive en el `detail` del evento `proposed` (l.369-372 registra `new_value` pero **no `old_value`**).
- `consolidated` ≠ `approved`: el recuerdo sigue `pending`, pero su contenido ya es el corrupto y será lo que se proponga/apruebe.

### 2.3 Por qué no se escuchó confirmación en la prueba del otoño

`_maybe_voice_proposal` (`conversation.py` l.334-337) devuelve `None` si `items` está vacío:

```python
if self._memory_service is None or not items:
    return None
```

Msg 865 → extracción `[]` → `stored_items=[]` → **no hay propuesta de voz**. El LLM, sin saberlo, afirmó que ya lo había guardado (msg 866). **La propuesta de voz solo existe en turnos que extraen candidatos** — no hay mecanismo que proponga recuerdos pending de turnos anteriores.

### 2.4 `_voice_pending` y `handle_voice_decision`

- 21:06: propuesta del recuerdo 19 emitida (fragmento n=5, perdida por el bug WS ya corregido) → `_voice_pending={19, 21:06}`.
- 21:42 (msg 861): `handle_voice_decision` encuentra el pending **expirado** (TTL 180 s) → lo limpia y devuelve `None` → extracción/consolidación → `stored=[19]` → `propose_for_voice` propone 19 de nuevo → `_voice_pending={19, 21:42}` → fragmento de propuesta emitido (proceso **anterior al fix WS**; su destino no es verificable, cycle_log perdido en el reinicio).
- 21:44 (msg 865): `handle_voice_decision` encuentra `_voice_pending={19}` con ~110 s de antigüedad (válido), pero el texto **no es una decisión** (no casa `_APPROVE_RE`/`_REJECT_RE`/`_CORRECT_RE`) → devuelve `None` y **conserva** el pending. **No hubo interpretación incorrecta.**
- Como la extracción fue vacía, no se emitió propuesta; `_voice_pending` quedó apuntando al recuerdo 19.

## 3. Secuencia real de ejecución

```
msg 859 (21:06) «…comida favorita es la sopa de lasaña.»
  → extract: favorite:comida="la sopa de lasaña" → INSERT id=19 pending
  → LLM responde → propose_for_voice(19) → fragmento n=5 → TTS WS lo pierde (bug ya corregido)
  → _voice_pending={19}

msg 861 (21:42) «…comida favorita es la sopa de la saña.» (typo)
  → handle_voice_decision: pending 21:06 expirado → limpia → None
  → extract: favorite:comida="la sopa de la saña" → _store_candidate
      → existing id=19 pending, valor distinto → UPDATE value + evento 'consolidated'
  → stored=[19] → propose_for_voice(19) → propuesta emitida (proceso pre-fix WS)
  → _voice_pending={19, 21:42}

msg 865 (21:44) «…estación favorita del año es el otoño.»
  → handle_voice_decision: pending 19 válido, texto no es decisión → None (pending conservado)
  → extract_candidates → [] (ver §2.1)
  → stored=[] → _maybe_voice_proposal → None → SIN propuesta de voz
  → LLM alucina «ya lo recordé» (msg 866)
```

## 4. Diferencia pending / consolidación / aprobación

| Concepto | Significado | Efecto |
|---|---|---|
| `pending` | Candidato inferido que **espera decisión** | Mutable: consolidación puede reescribir su valor sin aprobación |
| `consolidated` | Evento de auditoría: mismo key, valor distinto, existente no aprobado | **No** cambia el estado; solo registra la reescritura |
| `approved` | Confirmado por usuario (UI/voz) | Inmutable: un valor distinto crea `#alt` en `conflict`, nunca sobrescribe |

**Riesgo:** un pending corrupto por typo se propone y, si el usuario dice «sí» (o la UI aprueba), el typo queda `approved`. La consolidación no exige aprobación pero tampoco la bloquea.

## 5. Por qué no se escuchó la confirmación

**No porque se perdiera en TTS** (aunque el turno 21:42 corría en el proceso pre-fix), sino porque **en el turno 21:44 no se generó ninguna propuesta**: la extracción devolvió `[]` y `_maybe_voice_proposal` exige `items` no vacío. El LLM entonces mintió sobre el guardado.

## 6. Riesgos de modificar recuerdos pendientes

- La consolidación silenciosa propaga typos/STT-errors al valor pending.
- El evento `consolidated` no guarda `old_value` → el valor original solo existe en el `detail` de `proposed` (frágil).
- Un pending reescrito se re-propone con el valor corrupto; aprobarlo consolida el error.
- `_voice_pending` puede quedar apuntando a un recuerdo cuyo valor cambió entre propuesta y decisión (la decisión aprobaría el valor **nuevo**, no el pronunciado).

## 7. Corrección recomendada (NO implementada)

1. **Extractor** (`extractor.py`):
   - `_EXPLICIT_RE`: permitir prefijo opcional de wake word («JARVIS[,]») y «quiero que recuerdes/recuerdes que»; añadir `recuerdes` a la alternancia.
   - Patrón de favoritos: generalizar a `mi (\w+(?:\s+\w+)?) favorit[oa](?:\s+del\s+\w+)? es` o añadir «estación» a la lista y tolerar «del año».
   - Añadir patrón «se llama» para nombres de asistentes/personas.
2. **Consolidación** (`service.py` l.369-372): incluir `old_value` en el `detail` del evento `consolidated` (auditabilidad del valor previo).
3. **Propuesta de voz** (`conversation.py` l.334): evaluar proponer pendientes **recientes** aunque `stored_items` esté vacío (p. ej. consultar pendientes de los últimos N turnos), con tope de ruido; o al menos no dejar `_voice_pending` apuntando a un recuerdo consolidado cuyo valor cambió (re-proponer con el valor actual).
4. **LLM**: el system prompt debería indicar que los recuerdos quedan `pending` de aprobación para reducir alucinaciones de «ya lo guardé» (fuera del alcance de esta auditoría).

**Detenido. Sin implementación. No se inicia E6-M2.**
