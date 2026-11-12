"""Cancelación de eco acústico (AEC) por filtro adaptativo NLMS.

Problema: durante SPEAKING el micrófono capta la propia voz de JARVIS
(reproducida por el altavoz) y el VAD la interpreta como habla del
usuario -> falsos barge-in / autoactivación.

Solución: NLMS (Normalized Least Mean Squares) con la señal de referencia
= el audio EXACTO que se está reproduciendo (conocido por el sistema).
El filtro adaptativo estima la respuesta del canal acústico
(altavoz -> habitación -> micrófono) y la resta de la señal del mic.

No es un temporizador ni una heurística: es cancelación adaptativa real.
Limitaciones honestas:
- Convergencia inicial de ~1-2 s de audio (durante la cual el eco
  residual puede ser alto). El VAD se alimenta de la señal cancelada;
  el manager añade una ventana de calentamiento de barge-in
  (`barge_in_warmup_ms`) para no interrumpirse con su propio eco
  antes de que el filtro converja, y una barrera de duración mínima
  (`barge_in_min_ms`) como segunda línea.
- Si el usuario habla AL MISMO TIEMPO que JARVIS (doble habla), el NLMS
  puede divergir parcialmente; la doble barrera (duración mínima)
  reduce falsos positivos.
- La referencia se alinea con la reproducción real vía el callback de
  salida de `AudioManager` (no con el encolado), así que el retardo
  cubierto es el acústico real + latencia de buffer (~<256 ms con
  filter_len=4096 @16 kHz).
"""

from __future__ import annotations

import numpy as np


class EchoCanceller:
    """NLMS por bloques. `process(mic, ref)` devuelve la señal del mic
    con el eco estimado restado.

    `ref` debe contener las muestras de referencia que TERMINAN en el
    instante actual (alineadas con el final del bloque de mic), con
    longitud >= filter_len + len(mic) - 1. El manager obtiene esta
    ventana desde `AudioManager.playback_reference()`.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        filter_len: int = 4096,   # 256 ms de respuesta del canal
        mu: float = 0.1,          # paso NLMS (agregado por bloque)
        leakage: float = 1e-5,    # fuga anti-divergencia
        eps: float = 1e-6,        # regularización NLMS
        mic_gain: float = 1.0,    # ganancia digital aplicada al mic ANTES del AEC
    ) -> None:
        self.sample_rate = sample_rate
        self.filter_len = filter_len
        self.mu = mu
        self.leakage = leakage
        self.eps = eps
        # El manager aplica `input_gain` al bloque del mic ANTES de
        # process(), pero la referencia (playback_reference) NO se
        # amplifica. Para comparar potencias en el mismo dominio, la
        # referencia se escala por gain^2 en la detección de doble
        # habla; si no, mic_power/ref_power queda inflada gain^2 veces
        # y el detector marca doble habla SIEMPRE (NLMS congelado,
        # AEC nunca converge).
        self._gain2 = float(mic_gain) ** 2
        self.w = np.zeros(filter_len, dtype=np.float32)
        self._blocks = 0
        # Doble habla: True en el último bloque si el micrófono es
        # mucho más energico que el eco estimado (el usuario habla
        # mientras JARVIS reproduce). El manager lo usa para no
        # confundir divergencia por doble habla con AEC roto.
        self.in_double_talk = False

    @property
    def needed_ref(self) -> int:
        """Muestras de referencia necesarias por bloque de 512."""
        return self.filter_len + 512 - 1

    def process(self, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
        """Cancela el eco de `mic` usando `ref` como referencia.

        Devuelve un bloque float32 del mismo tamaño que `mic`.
        Si `ref` es insuficiente, devuelve `mic` sin modificar
        (el filtro no se actualiza con datos desalineados).
        """
        n = mic.shape[0]
        need = self.filter_len + n - 1
        if ref.shape[0] < need:
            return mic.astype(np.float32, copy=False)
        # Ventana de referencia alineada: ref[-1] ~ instante final del mic.
        seg = np.ascontiguousarray(ref[-need:])
        # X[i, j] = seg[i + filter_len - 1 - j]  (retardo j del eco)
        from numpy.lib.stride_tricks import sliding_window_view
        X = sliding_window_view(seg, self.filter_len)  # (n, filter_len)
        Xr = X[:, ::-1]                                # vista, sin copia
        mic64 = mic.astype(np.float64)
        echo = Xr @ self.w
        err = mic64 - echo
        # Detección de doble habla (estándar en AEC): si la potencia
        # del micrófono supera claramente la de la REFERENCIA, hay una
        # fuente extra (voz del usuario) además del eco. Se compara
        # contra la referencia y no contra el eco estimado: el eco
        # estimado siempre va por detrás durante la convergencia y
        # marcaría doble habla en cada arranque (deadlock).
        mic_power = float(np.mean(mic64 * mic64))
        ref_power = float(np.mean(seg.astype(np.float64) ** 2)) * self._gain2
        self.in_double_talk = (
            ref_power > 1e-8
            and mic_power > 2.0 * ref_power
        )
        if not self.in_double_talk:
            # NLMS agregado por bloque: equivale a la suma de las
            # actualizaciones por muestra  w += mu*err_t*x_t/(eps+||x_t||^2)
            # usando la w del inicio del bloque (aproximación de bloque).
            # NO se divide por n: cada muestra aporta su propio paso
            # normalizado; dividir por n haría la convergencia ~n veces
            # más lenta.
            xp = np.einsum("ij,ij->i", Xr, Xr) + self.eps
            self.w += self.mu * (Xr.T @ (err / xp))
            self.w *= (1.0 - self.leakage)
            # Guarda anti-divergencia: señales patológicas (DC, clipping)
            # pueden hacer divergir el NLMS; en ese caso se reinicia el
            # filtro en lugar de propagar NaN/inf a la señal del usuario.
            if not np.all(np.isfinite(self.w)):
                self.w.fill(0.0)
        self._blocks += 1
        return err.astype(np.float32)

    def reset(self) -> None:
        """Reinicia el filtro (nuevo turno / nueva fuente de audio)."""
        self.w.fill(0.0)
        self._blocks = 0
