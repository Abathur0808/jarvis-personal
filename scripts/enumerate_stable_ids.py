"""Enumerar dispositivos con stable_id."""
import sounddevice as sd

print("=== HOST APIS ===")
hostapis = sd.query_hostapis()
for i, ha in enumerate(hostapis):
    print(f"{i}: {ha['name']}")

print("\n=== DISPOSITIVOS CLAVE ===")
for i, d in enumerate(sd.query_devices()):
    name = d['name']
    if any(k in name.lower() for k in ['am310', 'aver', 'realtek', 'nvidia', 'hdmi']):
        hostapi_name = hostapis[d['hostapi']]['name']
        stable_id = f"{hostapi_name}|{name}"
        print(f"{i}: {name}")
        print(f"    hostapi={d['hostapi']} ({hostapi_name})")
        print(f"    stable_id={stable_id}")
        print(f"    input_ch={d['max_input_channels']} output_ch={d['max_output_channels']}")
        print(f"    sr={d['default_samplerate']}")
        print()
