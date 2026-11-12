# Esquema de Capacidades de Dispositivos

## AudioDeviceCapabilities

Representa las capacidades de un dispositivo de audio.

### Campos

#### Identificación
- `stable_id` (str): Identificador estable del dispositivo (hostapi|nombre)
- `name` (str): Nombre del dispositivo
- `device_type` (DeviceType): INPUT, OUTPUT o INPUT_OUTPUT
- `platform` (PlatformType): WINDOWS, LINUX, MACOS, IOS, ANDROID

#### Capacidades de Audio
- `sample_rates` (list[int]): Frecuencias de muestreo soportadas
- `channels` (list[int]): Número de canales soportados
- `formats` (list[AudioFormat]): Formatos de audio soportados

#### Capacidades de Buffer
- `min_buffer_size` (int | None): Tamaño mínimo de buffer
- `max_buffer_size` (int | None): Tamaño máximo de buffer
- `preferred_buffer_size` (int | None): Tamaño preferido de buffer

#### Capacidades de Latencia
- `min_latency_ms` (float | None): Latencia mínima en ms
- `max_latency_ms` (float | None): Latencia máxima en ms

#### Estado
- `is_available` (bool): Si el dispositivo está disponible
- `requires_permission` (bool): Si requiere permisos del sistema
- `permission_granted` (bool): Si los permisos están concedidos

#### Metadatos
- `manufacturer` (str): Fabricante del dispositivo
- `model` (str): Modelo del dispositivo
- `bus_type` (str): Tipo de bus (USB, Bluetooth, PCIe, Integrated)

### Ejemplo

```python
from backend.voice.universal import AudioDeviceCapabilities, DeviceType, PlatformType, AudioFormat

device = AudioDeviceCapabilities(
    stable_id="Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
    name="Micrófono (AVerMedia AM310 USB Microphone)",
    device_type=DeviceType.INPUT,
    platform=PlatformType.WINDOWS,
    sample_rates=[48000, 44100, 32000, 22050, 16000],
    channels=[1, 2],
    formats=[AudioFormat.FLOAT32],
    min_buffer_size=64,
    max_buffer_size=8192,
    preferred_buffer_size=512,
    min_latency_ms=5.0,
    max_latency_ms=50.0,
    is_available=True,
    requires_permission=False,
    permission_granted=True,
    manufacturer="AVerMedia",
    model="AM310",
    bus_type="USB",
)
```

## EnvironmentInfo

Representa información del entorno de ejecución.

### Campos

#### Plataforma
- `platform` (PlatformType): Tipo de plataforma
- `platform_version` (str): Versión de la plataforma
- `architecture` (str): Arquitectura (x86_64, arm64, etc.)

#### CPU
- `cpu_count` (int): Número de núcleos lógicos
- `cpu_name` (str): Nombre del procesador
- `cpu_freq_mhz` (float | None): Frecuencia de CPU en MHz

#### Memoria
- `total_memory_gb` (float): Memoria total en GB
- `available_memory_gb` (float): Memoria disponible en GB

#### GPU
- `gpu_available` (bool): Si hay GPU disponible
- `gpu_name` (str): Nombre de la GPU
- `gpu_memory_gb` (float | None): Memoria de GPU en GB

#### Almacenamiento
- `total_disk_gb` (float): Almacenamiento total en GB
- `available_disk_gb` (float): Almacenamiento disponible en GB

#### Red
- `network_available` (bool): Si hay red disponible
- `network_type` (str): Tipo de red (ethernet, wifi, etc.)

#### Permisos
- `microphone_permission` (CapabilityStatus): Estado del permiso de micrófono
- `camera_permission` (CapabilityStatus): Estado del permiso de cámara

#### Dependencias
- `dependencies` (dict[str, CapabilityStatus]): Estado de dependencias

### Ejemplo

```python
from backend.voice.universal import EnvironmentInfo, PlatformType, CapabilityStatus

env = EnvironmentInfo(
    platform=PlatformType.WINDOWS,
    platform_version="10.0.19045",
    architecture="AMD64",
    cpu_count=16,
    cpu_name="Intel(R) Core(TM) i7-10700K CPU @ 3.80GHz",
    cpu_freq_mhz=3800.0,
    total_memory_gb=32.0,
    available_memory_gb=16.0,
    gpu_available=True,
    gpu_name="NVIDIA GeForce RTX 2070",
    gpu_memory_gb=8.0,
    total_disk_gb=1000.0,
    available_disk_gb=500.0,
    network_available=True,
    network_type="ethernet",
    microphone_permission=CapabilityStatus.AVAILABLE,
    camera_permission=CapabilityStatus.AVAILABLE,
    dependencies={
        "sounddevice": CapabilityStatus.AVAILABLE,
        "numpy": CapabilityStatus.AVAILABLE,
        "psutil": CapabilityStatus.AVAILABLE,
        "faster_whisper": CapabilityStatus.AVAILABLE,
    },
)
```

## RuntimeProfile

Representa un perfil de ejecución basado en capacidades detectadas.

### Campos

#### Identificación
- `profile_id` (str): ID único del perfil
- `profile_name` (str): Nombre del perfil
- `version` (str): Versión del perfil

#### Configuración de Audio
- `sample_rate` (int): Frecuencia de muestreo (default: 16000)
- `block_size` (int): Tamaño de bloque (default: 512)
- `channels` (int): Número de canales (default: 1)
- `format` (AudioFormat): Formato de audio (default: FLOAT32)

#### Configuración de Procesamiento
- `vad_threshold_start` (float): Umbral de inicio de VAD
- `vad_threshold_end` (float): Umbral de fin de VAD
- `vad_silence_ms` (int): Silencio en ms para fin de habla

#### Configuración de STT
- `stt_model_size` (str): Tamaño del modelo (tiny, base, small, medium, large)
- `stt_device` (str): Dispositivo (auto, cpu, cuda)
- `stt_compute_type` (str): Tipo de cómputo (auto, int8, float16)

#### Configuración de TTS
- `tts_provider` (str): Proveedor de TTS (fish, edge, piper)
- `tts_voice` (str): Voz de TTS

#### Configuración de LLM
- `llm_model` (str): Modelo de LLM
- `llm_context_size` (int): Tamaño de contexto

#### Configuración de Rendimiento
- `max_concurrent_streams` (int): Máximo de streams concurrentes
- `buffer_size_multiplier` (float): Multiplicador de tamaño de buffer

#### Metadatos
- `created_at` (float): Timestamp de creación
- `environment_hash` (str): Hash del entorno

### Ejemplo

```python
from backend.voice.universal import RuntimeProfile, AudioFormat

profile = RuntimeProfile(
    profile_id="profile_abc12345",
    profile_name="Auto Profile (windows)",
    version="1.0",
    sample_rate=16000,
    block_size=512,
    channels=1,
    format=AudioFormat.FLOAT32,
    vad_threshold_start=0.015,
    vad_threshold_end=0.008,
    vad_silence_ms=900,
    stt_model_size="small",
    stt_device="cuda",
    stt_compute_type="float16",
    tts_provider="fish",
    tts_voice="default",
    llm_model="auto",
    llm_context_size=4096,
    max_concurrent_streams=1,
    buffer_size_multiplier=1.0,
    created_at=1699999999.0,
    environment_hash="abc12345",
)
```

## RemoteAudioSession

Representa una sesión de audio remoto.

### Campos

#### Identificación
- `session_id` (str): ID único de la sesión
- `client_id` (str): ID del cliente
- `client_type` (RemoteClientType): Tipo de cliente (IOS, ANDROID, WEB, DESKTOP)

#### Estado
- `state` (RemoteConnectionState): Estado de conexión
- `connected_at` (float | None): Timestamp de conexión
- `last_activity` (float): Última actividad

#### Configuración de Audio
- `sample_rate` (int): Frecuencia de muestreo
- `channels` (int): Número de canales
- `format` (RemoteAudioFormat): Formato de audio
- `codec` (RemoteAudioCodec): Codec de audio
- `quality` (RemoteAudioQuality): Calidad de audio

#### Buffering
- `buffer_size` (int): Tamaño de buffer
- `max_buffer_size` (int): Tamaño máximo de buffer
- `buffer_threshold` (int): Umbral de buffer

#### Estadísticas
- `packets_received` (int): Paquetes recibidos
- `packets_dropped` (int): Paquetes descartados
- `bytes_received` (int): Bytes recibidos
- `last_packet_time` (float | None): Último paquete

#### Autenticación
- `authenticated` (bool): Si está autenticado
- `auth_token` (str | None): Token de autenticación
- `auth_expires_at` (float | None): Expiración del token

### Ejemplo

```python
from backend.voice.universal import RemoteAudioSession, RemoteClientType, RemoteConnectionState, RemoteAudioFormat, RemoteAudioCodec, RemoteAudioQuality

session = RemoteAudioSession(
    session_id="session_abc123",
    client_id="client_ios_001",
    client_type=RemoteClientType.IOS,
    state=RemoteConnectionState.AUTHENTICATED,
    connected_at=1699999999.0,
    last_activity=1699999999.0,
    sample_rate=16000,
    channels=1,
    format=RemoteAudioFormat.PCM_FLOAT32,
    codec=RemoteAudioCodec.RAW_PCM,
    quality=RemoteAudioQuality.MEDIUM,
    buffer_size=1024,
    max_buffer_size=8192,
    buffer_threshold=512,
    packets_received=100,
    packets_dropped=5,
    bytes_received=102400,
    last_packet_time=1699999999.0,
    authenticated=True,
    auth_token="token_abc123",
    auth_expires_at=1700003599.0,
)
```

## RemoteAudioConfig

Configuración de audio remoto.

### Campos

#### Transporte
- `transport` (str): Tipo de transporte (websocket, webrtc, udp)
- `encryption` (bool): Si usar cifrado
- `compression` (bool): Si usar compresión

#### Audio
- `sample_rate` (int): Frecuencia de muestreo
- `channels` (int): Número de canales
- `format` (RemoteAudioFormat): Formato de audio
- `codec` (RemoteAudioCodec): Codec de audio
- `quality` (RemoteAudioQuality): Calidad de audio

#### Buffering
- `buffer_size` (int): Tamaño de buffer
- `max_buffer_size` (int): Tamaño máximo de buffer
- `buffer_threshold` (int): Umbral de buffer

#### Timeouts
- `connection_timeout_s` (float): Timeout de conexión
- `idle_timeout_s` (float): Timeout de inactividad
- `packet_timeout_s` (float): Timeout de paquetes

#### Reconexión
- `max_reconnect_attempts` (int): Máximo de intentos de reconexión
- `reconnect_delay_s` (float): Delay de reconexión
- `reconnect_backoff` (float): Backoff de reconexión

### Ejemplo

```python
from backend.voice.universal import RemoteAudioConfig, RemoteAudioFormat, RemoteAudioCodec, RemoteAudioQuality

config = RemoteAudioConfig(
    transport="websocket",
    encryption=True,
    compression=False,
    sample_rate=16000,
    channels=1,
    format=RemoteAudioFormat.PCM_FLOAT32,
    codec=RemoteAudioCodec.RAW_PCM,
    quality=RemoteAudioQuality.MEDIUM,
    buffer_size=1024,
    max_buffer_size=8192,
    buffer_threshold=512,
    connection_timeout_s=30.0,
    idle_timeout_s=300.0,
    packet_timeout_s=5.0,
    max_reconnect_attempts=5,
    reconnect_delay_s=1.0,
    reconnect_backoff=2.0,
)
```
