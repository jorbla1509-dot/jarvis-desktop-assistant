@echo off
setlocal
set "JARVIS_DIR=%~dp0"
cd /d "%JARVIS_DIR%"
set "TEMP=%JARVIS_DIR%tmp"
set "TMP=%JARVIS_DIR%tmp"
set "TMPDIR=%JARVIS_DIR%tmp"
for %%I in ("%JARVIS_DIR%..\pip_cache") do set "PIP_CACHE_DIR=%%~fI"
for %%I in ("%JARVIS_DIR%..\playwright_browsers") do set "PLAYWRIGHT_BROWSERS_PATH=%%~fI"

if not exist "%JARVIS_DIR%venv\Scripts\pythonw.exe" (
    echo No existe el entorno virtual. Ejecuta instalar_jarvis.bat primero.
    pause
    exit /b 1
)

"%JARVIS_DIR%venv\Scripts\python.exe" -c "import PyQt6, vosk, pyperclip, uvicorn"
if errorlevel 1 (
    echo Faltan dependencias. Ejecuta instalar_jarvis.bat primero.
    pause
    exit /b 1
)

"%JARVIS_DIR%venv\Scripts\python.exe" "%JARVIS_DIR%setup_offline_voice.py" --check
if errorlevel 1 (
    echo El modelo local de voz no esta listo. Ejecuta instalar_jarvis.bat.
    pause
    exit /b 1
)

start "" "%JARVIS_DIR%venv\Scripts\pythonw.exe" "%JARVIS_DIR%jarvis_desktop.py"
exit /b 0
