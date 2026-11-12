# Contrato de Fuente de Audio

## AudioInputAdapter

Interfaz para adaptadores de entrada de audio.

### Métodos

#### `start_capture(callback)`
Inicia la captura de audio.

**Argumentos:**
- `callback` (Callable[[np.ndarray, float, Any], None]): Función que recibe (bloque, timestamp, status)

**Retorna:**
- `None`

**Ejemplo:**
```python
from backend.voice.universal import AudioInputAdapter

class MyAudioInput(AudioInputAdapter):
    def start_capture(self, callback):
        # Implementar captura
        pass
    
    def stop_capture(self):
        # Implementar detención
        pass
    
    def get_capabilities(self):
        # Devolver capacidades
        pass
    
    def is_available(self):
        # Verificar disponibilidad
        pass
```

#### `stop_capture()`
Detiene la captura de audio.

**Retorna:**
- `None`

#### `get_capabilities()`
Devuelve las capacidades del dispositivo.

**Retorna:**
- `AudioDeviceCapabilities`: Capacidades del dispositivo

#### `is_available()`
Verifica si el dispositivo está disponible.

**Retorna:**
- `bool`: True si está disponible

## AudioOutputAdapter

Interfaz para adaptadores de salida de audio.

### Métodos

#### `play(audio, *, sample_rate=None, cancel_check=None)`
Reproduce audio.

**Argumentos:**
- `audio` (np.ndarray): Array de audio float32 mono
- `sample_rate` (int | None): Frecuencia de muestreo del audio
- `cancel_check` (Callable[[], bool] | None): Función para verificar cancelación

**Retorna:**
- `None`

**Ejemplo:**
```python
from backend.voice.universal import AudioOutputAdapter

class MyAudioOutput(AudioOutputAdapter):
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        # Implementar reproducción
        pass
    
    def stop_playback(self):
        # Implementar detención
        pass
    
    def get_capabilities(self):
        # Devolver capacidades
        pass
    
    def is_available(self):
        # Verificar disponibilidad
        pass
```

#### `stop_playback()`
Detiene la reproducción.

**Retorna:**
- `None`

#### `get_capabilities()`
Devuelve las capacidades del dispositivo.

**Retorna:**
- `AudioDeviceCapabilities`: Capacidades del dispositivo

#### `is_available()`
Verifica si el dispositivo está disponible.

**Retorna:**
- `bool`: True si está disponible

## AudioDeviceDiscovery

Interfaz para descubrimiento de dispositivos de audio.

### Métodos

#### `discover_input_devices()`
Descubre dispositivos de entrada disponibles.

**Retorna:**
- `list[AudioDeviceCapabilities]`: Lista de dispositivos de entrada

#### `discover_output_devices()`
Descubre dispositivos de salida disponibles.

**Retorna:**
- `list[AudioDeviceCapabilities]`: Lista de dispositivos de salida

#### `discover_all_devices()`
Descubre todos los dispositivos disponibles.

**Retorna:**
- `list[AudioDeviceCapabilities]`: Lista de todos los dispositivos

## AudioHotplugMonitor

Interfaz para monitoreo de conexión/desconexión de dispositivos.

### Métodos

#### `start_monitoring()`
Inicia el monitoreo de dispositivos.

**Retorna:**
- `None`

#### `stop_monitoring()`
Detiene el monitoreo de dispositivos.

**Retorna:**
- `None`

#### `add_listener(callback)`
Añade un listener para eventos de dispositivos.

**Argumentos:**
- `callback` (Callable[[str, AudioDeviceCapabilities], None]): Función que recibe (evento, capacidades)
  - `evento`: 'added' | 'removed' | 'changed'
  - `capacidades`: AudioDeviceCapabilities

**Retorna:**
- `None`

#### `remove_listener(callback)`
Elimina un listener.

**Argumentos:**
- `callback` (Callable[[str, AudioDeviceCapabilities], None]): Callback a eliminar

**Retorna:**
- `None`

## EnvironmentDiscovery

Interfaz para descubrimiento del entorno de ejecución.

### Métodos

#### `discover_environment()`
Descubre información del entorno actual.

**Retorna:**
- `EnvironmentInfo`: Información del entorno

#### `check_permissions()`
Verifica permisos del sistema.

**Retorna:**
- `dict[str, CapabilityStatus]`: Estado de permisos

#### `check_dependencies()`
Verifica dependencias del sistema.

**Retorna:**
- `dict[str, CapabilityStatus]`: Estado de dependencias

## HardwareCapabilityProvider

Interfaz para proveedor de capacidades de hardware.

### Métodos

#### `get_cpu_info()`
Devuelve información de la CPU.

**Retorna:**
- `dict[str, Any]`: Información de CPU

#### `get_memory_info()`
Devuelve información de la memoria.

**Retorna:**
- `dict[str, Any]`: Información de memoria

#### `get_gpu_info()`
Devuelve información de la GPU.

**Retorna:**
- `dict[str, Any]`: Información de GPU

#### `get_storage_info()`
Devuelve información del almacenamiento.

**Retorna:**
- `dict[str, Any]`: Información de almacenamiento

## RuntimeProfileManager

Interfaz para gestión de perfiles de ejecución.

### Métodos

#### `generate_profile(environment)`
Genera un perfil basado en el entorno.

**Argumentos:**
- `environment` (EnvironmentInfo): Información del entorno

**Retorna:**
- `RuntimeProfile`: Perfil generado

#### `get_profile(profile_id)`
Obtiene un perfil por ID.

**Argumentos:**
- `profile_id` (str): ID del perfil

**Retorna:**
- `RuntimeProfile | None`: Perfil o None si no existe

#### `list_profiles()`
Lista todos los perfiles disponibles.

**Retorna:**
- `list[RuntimeProfile]`: Lista de perfiles

#### `save_profile(profile)`
Guarda un perfil.

**Argumentos:**
- `profile` (RuntimeProfile): Perfil a guardar

**Retorna:**
- `None`

#### `load_profile(profile_id)`
Carga un perfil desde almacenamiento.

**Argumentos:**
- `profile_id` (str): ID del perfil

**Retorna:**
- `RuntimeProfile | None`: Perfil o None si no existe
