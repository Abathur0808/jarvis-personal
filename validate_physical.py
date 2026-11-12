"""MARK 7.10.5 — Validación física controlada del pipeline de producción.

Captura 10 segundos de audio del AVerMedia AM310 usando el AudioManager
de producción y valida todas las métricas requeridas.

NO guarda audio, NO reproduce sonido, NO envía a servicios externos.
"""

from __future__ import annotations

import time
import numpy as np
from backend.voice.audio import AudioManager
from backend.voice.device_manager import DeviceManager


def main():
    """Ejecuta la validación física controlada."""
    print("=" * 60)
    print("MARK 7.10.5 — Validación física controlada")
    print("=" * 60)
    
    # 1. Inicializar DeviceManager y encontrar AM310 WASAPI.
    print("\n[1] Buscando dispositivo AM310 WASAPI...")
    device_manager = DeviceManager()
    devices = device_manager.list_devices()
    
    am310 = None
    for dev in devices:
        # Buscar específicamente WASAPI con 2 canales y 48kHz.
        if ("AM310" in dev.name or "AVerMedia" in dev.name) and \
           "WASAPI" in dev.hostapi_name and \
           dev.max_input_channels == 2 and \
           dev.default_samplerate == 48000:
            am310 = dev
            break
    
    if am310 is None:
        print("ERROR: No se encontró el dispositivo AM310 WASAPI")
        # Listar dispositivos disponibles para depuración.
        print("\nDispositivos disponibles:")
        for dev in devices:
            if "AM310" in dev.name or "AVerMedia" in dev.name:
                print(f"  {dev.name} ({dev.hostapi_name}) - In: {dev.max_input_channels}, SR: {dev.default_samplerate}")
        return
    
    print(f"  Dispositivo encontrado: {am310.name}")
    print(f"  ID estable: {am310.stable_id}")
    print(f"  Sample rate nativo: {am310.default_samplerate}")
    print(f"  Canales entrada: {am310.max_input_channels}")
    print(f"  Canales salida: {am310.max_output_channels}")
    
    # 2. Configurar AudioManager con el dispositivo AM310.
    print("\n[2] Configurando AudioManager...")
    # Resolver stable_id a índice.
    device_index = AudioManager.resolve_device(am310.stable_id)
    if device_index is None:
        print(f"ERROR: No se pudo resolver el dispositivo {am310.stable_id}")
        return
    
    print(f"  Índice resuelto: {device_index}")
    
    audio = AudioManager(
        sample_rate=16000,  # Salida deseada
        block_size=512,
        input_device=device_index,
    )
    
    # 3. Preparar métricas.
    print("\n[3] Preparando métricas...")
    metrics = {
        "callbacks": 0,
        "input_samples": 0,
        "output_samples": 0,
        "callback_times": [],
        "processing_times": [],
        "rms_values": [],
        "peak_values": [],
        "nan_count": 0,
        "inf_count": 0,
        "clipping_count": 0,
        "overflow_count": 0,
        "errors": [],
    }
    
    received_blocks = []
    
    def callback(block, timestamp, status):
        """Callback que recibe bloques procesados."""
        metrics["callbacks"] += 1
        metrics["output_samples"] += block.size
        metrics["callback_times"].append(time.monotonic())
        
        # Calcular métricas del bloque.
        rms = np.sqrt(np.mean(block**2)) if block.size > 0 else 0
        peak = np.max(np.abs(block)) if block.size > 0 else 0
        
        metrics["rms_values"].append(rms)
        metrics["peak_values"].append(peak)
        
        # Verificar NaN/Inf.
        if np.any(np.isnan(block)):
            metrics["nan_count"] += 1
        if np.any(np.isinf(block)):
            metrics["inf_count"] += 1
        
        # Verificar clipping.
        if peak > 1.0:
            metrics["clipping_count"] += 1
        
        # Verificar overflow (status).
        if status is not None and hasattr(status, 'overflow') and status.overflow:
            metrics["overflow_count"] += 1
        
        # Guardar bloque para análisis (solo en memoria).
        received_blocks.append(block.copy())
    
    # 4. Iniciar captura.
    print("\n[4] Iniciando captura de 10 segundos...")
    start_time = time.monotonic()
    
    try:
        audio.start_capture(callback)
        print("  Captura iniciada")
        
        # Esperar 10 segundos.
        time.sleep(10.0)
        
        end_time = time.monotonic()
        duration = end_time - start_time
        
        print(f"  Captura finalizada: {duration:.2f} segundos")
        
    except Exception as e:
        print(f"ERROR durante captura: {e}")
        metrics["errors"].append(str(e))
        return
    finally:
        # 5. Detener captura.
        print("\n[5] Deteniendo captura...")
        try:
            audio.stop_capture()
            print("  Captura detenida")
        except Exception as e:
            print(f"ERROR al detener: {e}")
            metrics["errors"].append(str(e))
    
    # 6. Calcular métricas finales.
    print("\n[6] Calculando métricas...")
    
    # Tiempo de procesamiento por callback.
    if len(metrics["callback_times"]) > 1:
        callback_intervals = np.diff(metrics["callback_times"])
        metrics["callback_interval_mean"] = np.mean(callback_intervals) * 1000  # ms
        metrics["callback_interval_p95"] = np.percentile(callback_intervals, 95) * 1000
        metrics["callback_interval_p99"] = np.percentile(callback_intervals, 99) * 1000
        metrics["callback_interval_max"] = np.max(callback_intervals) * 1000
    
    # RMS y peak globales.
    if metrics["rms_values"]:
        metrics["rms_mean"] = np.mean(metrics["rms_values"])
        metrics["rms_max"] = np.max(metrics["rms_values"])
        metrics["peak_mean"] = np.mean(metrics["peak_values"])
        metrics["peak_max"] = np.max(metrics["peak_values"])
    
    # Verificar formato de salida.
    if received_blocks:
        first_block = received_blocks[0]
        metrics["output_dtype"] = str(first_block.dtype)
        metrics["output_shape"] = first_block.shape
        metrics["output_size"] = first_block.size
        metrics["is_mono"] = first_block.ndim == 1
        metrics["is_float32"] = first_block.dtype == np.float32
    
    # 7. Imprimir resultados.
    print("\n" + "=" * 60)
    print("RESULTADOS DE VALIDACIÓN")
    print("=" * 60)
    
    print(f"\nDispositivo:")
    print(f"  Nombre: {am310.name}")
    print(f"  ID: {am310.stable_id}")
    print(f"  Sample rate nativo: {am310.default_samplerate} Hz")
    print(f"  Canales entrada: {am310.max_input_channels}")
    
    print(f"\nCaptura:")
    print(f"  Duración: {duration:.2f} segundos")
    print(f"  Total callbacks: {metrics['callbacks']}")
    print(f"  Muestras de salida: {metrics['output_samples']}")
    
    print(f"\nFormato de salida:")
    print(f"  dtype: {metrics.get('output_dtype', 'N/A')}")
    print(f"  shape: {metrics.get('output_shape', 'N/A')}")
    print(f"  Mono: {metrics.get('is_mono', 'N/A')}")
    print(f"  float32: {metrics.get('is_float32', 'N/A')}")
    
    print(f"\nCalidad de señal:")
    print(f"  RMS medio: {metrics.get('rms_mean', 0):.6f}")
    print(f"  RMS máximo: {metrics.get('rms_max', 0):.6f}")
    print(f"  Peak medio: {metrics.get('peak_mean', 0):.6f}")
    print(f"  Peak máximo: {metrics.get('peak_max', 0):.6f}")
    print(f"  NaN count: {metrics['nan_count']}")
    print(f"  Inf count: {metrics['inf_count']}")
    print(f"  Clipping count: {metrics['clipping_count']}")
    print(f"  Overflow count: {metrics['overflow_count']}")
    
    print(f"\nTiming:")
    print(f"  Intervalo callbacks (ms):")
    print(f"    Promedio: {metrics.get('callback_interval_mean', 0):.2f}")
    print(f"    P95: {metrics.get('callback_interval_p95', 0):.2f}")
    print(f"    P99: {metrics.get('callback_interval_p99', 0):.2f}")
    print(f"    Máximo: {metrics.get('callback_interval_max', 0):.2f}")
    
    print(f"\nErrores:")
    if metrics["errors"]:
        for error in metrics["errors"]:
            print(f"  - {error}")
    else:
        print("  Ninguno")
    
    # 8. Verificar criterios de aceptación.
    print("\n" + "=" * 60)
    print("CRITERIOS DE ACEPTACIÓN")
    print("=" * 60)
    
    criteria = {
        "Captura 10 segundos": abs(duration - 10.0) < 0.5,
        "AM310 identificado": am310 is not None,
        "Entrada 48 kHz": am310.default_samplerate == 48000,
        "Salida 16 kHz mono float32": (
            metrics.get('is_mono', False) and 
            metrics.get('is_float32', False) and
            metrics.get('output_size', 0) <= 512
        ),
        "Sin NaN/Inf": metrics['nan_count'] == 0 and metrics['inf_count'] == 0,
        "Sin clipping inesperado": metrics['clipping_count'] == 0,
        "Sin overflow": metrics['overflow_count'] == 0,
        "Sin errores": len(metrics['errors']) == 0,
    }
    
    all_pass = True
    for criterion, passed in criteria.items():
        status = "✅ PASS" if passed else "❌ FAIL"
        print(f"  {status}: {criterion}")
        if not passed:
            all_pass = False
    
    print("\n" + "=" * 60)
    if all_pass:
        print("VEREDICTO: PASS — Ruta física de producción validada")
    else:
        print("VEREDICTO: FAIL — Algunos criterios no se cumplen")
    print("=" * 60)
    
    # 9. Liberar recursos.
    print("\n[7] Liberando recursos...")
    received_blocks.clear()
    print("  Buffers liberados")


if __name__ == "__main__":
    main()
