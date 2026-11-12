"""Enumerar dispositivos de audio reales."""
import sounddevice as sd

print("=== HOST APIS ===")
for i, ha in enumerate(sd.query_hostapis()):
    print(f"{i}: {ha['name']}")

print("\n=== DISPOSITIVOS DE ENTRADA ===")
for i, d in enumerate(sd.query_devices()):
    if d['max_input_channels'] > 0:
        print(f"{i}: {d['name']} | hostapi={d['hostapi']} | ch={d['max_input_channels']} | sr={d['default_samplerate']}")

print("\n=== DISPOSITIVOS DE SALIDA ===")
for i, d in enumerate(sd.query_devices()):
    if d['max_output_channels'] > 0:
        print(f"{i}: {d['name']} | hostapi={d['hostapi']} | ch={d['max_output_channels']} | sr={d['default_samplerate']}")
