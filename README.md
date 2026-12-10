# JARVIS

Asistente híbrido de escritorio en desarrollo: voz y automatización corren localmente en Windows; el razonamiento usa Groq Cloud y las acciones web se ejecutan desde el navegador persistente local.

## Arranque

En una instalacion nueva, ejecuta `instalar_jarvis.bat` una vez. Instala las dependencias, Chromium de Playwright y el modelo local de español.

1. Configura `GROQ_API_KEY` en `.env` (parte de `.env.example`).
2. Si el modelo de voz local no está instalado, ejecuta `venv\Scripts\python.exe setup_offline_voice.py` una sola vez.
3. Ejecuta `iniciar_jarvis.bat`.

Después de instalar, Jarvis abre la consola web local en `http://127.0.0.1:8000` y deja disponible el orbe de escritorio. Di «Jarvis» para activar una sesión de voz continua. Di «Jarvis, duerme» para volver al modo de espera. El menú del orbe o la bandeja permite pausar el micrófono por completo y salir.

## Voz y privacidad

El wake word, la detección del modo sueño y la transcripción de comandos usan Vosk con el modelo español pequeño, procesado en el equipo. En modo de espera, el micrófono captura audio en memoria para reconocer localmente la activación; no se envían fragmentos de audio a Google. Cuando Jarvis atiende una orden, el texto y el contexto necesario se envían a Groq Cloud para generar la respuesta. La voz de salida usa Edge TTS. La captura opcional del botón de micrófono en la consola web usa Web Speech del navegador y puede depender del proveedor del navegador; para mantener el reconocimiento dentro del equipo, usa el micrófono del orbe de escritorio.

El modelo está en `models/vosk-model-small-es-0.42` y se puede reemplazar con `JARVIS_VOSK_MODEL_DIR`. Para comprobarlo sin usar el micrófono:

```powershell
venv\Scripts\python.exe setup_offline_voice.py --check
```

La precisión del modelo pequeño puede variar con ruido, distancia y acento. La captura se puede pausar desde el orbe o la bandeja del sistema.

## Seguridad antes de usarlo

Jarvis ejecuta herramientas de PowerShell y Python con los permisos de tu cuenta de Windows y puede interactuar con aplicaciones y sesiones web. El servidor solo admite `127.0.0.1` o `localhost`; nunca lo publiques en una IP de red ni lo expongas mediante un túnel. La clave API permanece en `.env` en texto plano y debe quedar fuera del repositorio. Las aprobaciones cubren instalaciones de skills y borrados fuera del workspace; no todas las acciones de shell, GUI o formularios web tienen una confirmación adicional.

## Memoria personal

Jarvis solo guarda recuerdos cuando se lo pides explícitamente, por ejemplo «recuerda que prefiero respuestas breves». Después puede buscar esa nota y olvidarla con tu instrucción. La memoria está en `memory.sqlite3` dentro del proyecto, no se adjunta automáticamente a cada mensaje enviado a Groq y queda excluida de Git.

## Automatización

Jarvis puede buscar y leer páginas, usar Playwright en el perfil aislado `perfil_navegador`, controlar aplicaciones y ventanas, y operar archivos y scripts en Windows. El perfil persistente puede contener sesiones de inicio de sesión; no lo compartas. Instalar skills y guardar nuevas credenciales pide aprobación en la interfaz y permite responder «sí» o «no» por voz.

El servidor web escucha solo en loopback por defecto (`127.0.0.1`). La aprobación de origen protege las rutas del navegador local.

## Desarrollo

- Backend y herramientas: `backend/`
- Interfaz web local: `frontend/`
- Aplicación de escritorio y ciclo de vida: `jarvis_desktop.py`
- Variables: `.env.example`
- Dependencias: `requirements.txt`
- Pruebas: `python -m unittest discover -s tests`

No se incluye el binario del modelo Vosk en Git; `setup_offline_voice.py` lo descarga de la fuente oficial y verifica los archivos antes de instalarlo.
