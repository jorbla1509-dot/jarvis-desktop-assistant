@echo off
setlocal
set "JARVIS_DIR=%~dp0"
cd /d "%JARVIS_DIR%"
set "TEMP=%JARVIS_DIR%tmp"
set "TMP=%JARVIS_DIR%tmp"
set "TMPDIR=%JARVIS_DIR%tmp"
for %%I in ("%JARVIS_DIR%..\pip_cache") do set "PIP_CACHE_DIR=%%~fI"
for %%I in ("%JARVIS_DIR%..\playwright_browsers") do set "PLAYWRIGHT_BROWSERS_PATH=%%~fI"

if not exist "%JARVIS_DIR%venv\Scripts\python.exe" (
    echo Creando entorno virtual de JARVIS...
    python -m venv "%JARVIS_DIR%venv"
    if errorlevel 1 goto :error
)

"%JARVIS_DIR%venv\Scripts\python.exe" -m pip install --cache-dir "%PIP_CACHE_DIR%" -r "%JARVIS_DIR%requirements.txt"
if errorlevel 1 goto :error

"%JARVIS_DIR%venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto :error

"%JARVIS_DIR%venv\Scripts\python.exe" "%JARVIS_DIR%setup_offline_voice.py"
if errorlevel 1 goto :error

echo.
echo Instalacion terminada. Configura GROQ_API_KEY en .env y ejecuta iniciar_jarvis.bat.
pause
exit /b 0

:error
echo.
echo La instalacion fallo. Revisa el mensaje anterior y vuelve a intentarlo.
pause
exit /b 1
