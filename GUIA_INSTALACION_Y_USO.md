# Guía de instalación y uso de JARVIS

JARVIS es un asistente híbrido experimental para Windows. El reconocimiento de voz de escritorio se procesa localmente con Vosk; las respuestas de lenguaje se generan con Groq Cloud. Puede manejar programas, archivos, ventanas y páginas web usando los permisos de la cuenta de Windows que lo ejecuta.

## Requisitos

- Windows 10 u 11 de 64 bits.
- Python 3.11 o una versión compatible con las dependencias del proyecto. Si la instalación falla con una versión muy reciente, usa Python 3.11.
- Conexión a Internet durante la instalación y para las funciones de Groq, búsqueda web y voz de salida.
- Una clave API de Groq. La clave no se incluye en el repositorio.
- Micrófono para usar la activación por voz.

## Descargar e instalar

### Descargar desde GitHub

1. Abre la página del repositorio público de JARVIS en GitHub.
2. Selecciona **Code → Download ZIP** y descomprime el archivo en una carpeta que puedas modificar, por ejemplo `C:\Jarvis`.
3. También puedes clonar el repositorio con Git:

```powershell
git clone <URL_DEL_REPOSITORIO>
cd <NOMBRE_DEL_REPOSITORIO>
```

### Instalar dependencias

1. Instala Python para Windows y activa la opción para añadir Python al `PATH`.
2. Abre la carpeta descomprimida o clonada en el Explorador.
3. Ejecuta `instalar_jarvis.bat`. El instalador crea un entorno virtual, instala las dependencias, descarga Chromium para Playwright y prepara el modelo de voz español de Vosk.
4. Crea `.env` copiando `.env.example` y guarda allí tu clave:

```env
GROQ_API_KEY=pega_aqui_tu_clave
```

No compartas la clave ni la pegues en código, capturas públicas o incidencias. El archivo `.env` está excluido de Git.
5. Ejecuta `iniciar_jarvis.bat`.

La primera instalación necesita Internet y puede tardar mientras descarga paquetes, Chromium y el modelo de voz. Si SmartScreen muestra una advertencia sobre un proyecto que descargaste, verifica el origen del repositorio antes de continuar.

## Cómo utilizarlo

Al iniciar, JARVIS abre el orbe de escritorio y la consola web local. La consola se sirve en `http://127.0.0.1:8000` en el mismo equipo.

- Di **«Jarvis»** para activar la sesión de voz.
- Habla con naturalidad después de la activación.
- Di **«Jarvis, duerme»** para detener la sesión activa y volver a esperar la palabra de activación.
- Usa el menú del orbe o el icono de la bandeja para pausar el micrófono por completo o salir de la aplicación.
- También puedes escribir instrucciones en la consola web.

La palabra de activación y la transcripción por voz de escritorio usan el modelo local de Vosk. El texto de la solicitud se envía a Groq para generar respuestas. El botón de micrófono de la consola web puede usar el servicio de reconocimiento del navegador.

## Qué puede hacer

Según las herramientas habilitadas, JARVIS puede:

- Responder preguntas y buscar información en la web.
- Abrir aplicaciones, consultar el estado del equipo y automatizar ventanas mediante teclado y ratón.
- Leer, crear y organizar archivos dentro de su espacio de trabajo.
- Abrir e interactuar con páginas web en un perfil de navegador persistente.
- Recordar datos cuando se lo pidas explícitamente.
- Instalar habilidades modulares después de solicitar aprobación.

JARVIS es un proyecto en desarrollo. Algunas acciones pueden fallar según el sitio, la versión de Windows, el micrófono o los límites del proveedor de modelos.

## Seguridad y privacidad

JARVIS puede ejecutar PowerShell y Python con los permisos de tu usuario, interactuar con aplicaciones y operar sesiones web iniciadas en su perfil. Trata las instrucciones como si fueran acciones directas en tu equipo y supervisa las operaciones importantes. Las confirmaciones existentes no cubren todas las acciones de shell, GUI o formularios web. No es un entorno aislado ni un sandbox.

La clave de Groq se guarda en `.env` en texto plano en tu equipo. No publiques ese archivo. Las sesiones del navegador, la memoria local y los archivos creados por el usuario son datos privados y deben permanecer fuera del repositorio. JARVIS envía a Groq el texto de las solicitudes y el contexto necesario para responder; no envía el audio de espera del micrófono de escritorio.

El servidor web solo está configurado para `127.0.0.1` o `localhost`. No cambies esa configuración para exponerlo a Internet o a otros equipos sin diseñar y revisar primero autenticación, permisos y transporte seguro.

## Actualizar

Descarga o integra la nueva versión desde GitHub. Si usas Git, abre PowerShell en la carpeta del proyecto y ejecuta:

```powershell
git pull
```

Después vuelve a ejecutar `instalar_jarvis.bat` para actualizar dependencias y abre JARVIS con `iniciar_jarvis.bat`. Conserva tu `.env`; no lo reemplaces con archivos del repositorio.

## Publicar cambios en GitHub

Para el mantenedor del proyecto:

1. Revisa `.gitignore` y confirma que `.env`, `.env.*` (excepto `.env.example`), `perfil_navegador`, `memory.sqlite3*`, `venv`, `logs`, `tmp`, `workspace`, el modelo descargado de Vosk y las skills generadas no se incluyan.
2. Inicializa Git en la carpeta raíz si todavía no existe: `git init`.
3. Revisa cuidadosamente lo que se va a publicar con `git status --short` y `git diff --cached --name-only` antes de confirmar cambios. No uses `git add -f` para archivos ignorados con datos personales.
4. Añade los archivos del proyecto, crea un commit y crea un repositorio público en GitHub. Conecta el remoto que GitHub indique y sube la rama principal.
5. Antes de publicar, busca claves, tokens, cookies, capturas, rutas personales y datos privados en los archivos que vas a subir. Si una clave llegó a un commit, elimínala del historial y revócala en el proveedor; borrar el archivo en un commit posterior no invalida la clave.
6. Elige y añade una licencia si quieres permitir que otros reutilicen, modifiquen o distribuyan el código. Sin licencia explícita, el público puede ver el repositorio, pero no recibe automáticamente permisos de reutilización.

El proyecto aún no tiene un repositorio Git inicializado. Por eso, comprueba el listado staged después de `git init` y antes de subir el primer commit.
