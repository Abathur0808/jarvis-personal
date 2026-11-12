import sounddevice as sd
import numpy as np
import time

def cb(indata, frames, time_info, status):
    print(f"type={type(time_info)}")
    print(f"has_get={hasattr(time_info, 'get')}")
    print(f"attrs={[a for a in dir(time_info) if not a.startswith('_')]}")
    if hasattr(time_info, "current_time"):
        print(f"current_time={time_info.current_time}")
    if hasattr(time_info, "get"):
        try:
            ct = time_info.get("current_time")
            print(f"get('current_time')={ct}")
        except Exception as e:
            print(f"get() failed: {e}")
    sd.stop()

stream = sd.InputStream(samplerate=16000, channels=1, dtype="float32", callback=cb)
stream.start()
time.sleep(0.5)
stream.stop()
stream.close()
