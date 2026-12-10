from __future__ import annotations

import argparse
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from backend.config import TMP_DIR, VOSK_MODEL_DIR

MODEL_NAME = "vosk-model-small-es-0.42"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
REQUIRED_FILES = ("am/final.mdl", "graph/HCLr.fst", "graph/Gr.fst")


def _model_is_ready(path: Path) -> bool:
    return path.is_dir() and all((path / rel).is_file() for rel in REQUIRED_FILES)


def _safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.infolist():
        target = (destination / member.filename).resolve()
        if target != root and root not in target.parents:
            raise ValueError(f"Ruta insegura dentro del archivo del modelo: {member.filename}")
        archive.extract(member, destination)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepara el reconocimiento de voz local en español para JARVIS.")
    parser.add_argument("--check", action="store_true", help="Solo verifica que el modelo esté completo y pueda cargarse.")
    args = parser.parse_args()
    if _model_is_ready(VOSK_MODEL_DIR):
        if args.check:
            from vosk import Model, SetLogLevel
            SetLogLevel(-1)
            Model(str(VOSK_MODEL_DIR))
            print(f"Modelo español local listo: {VOSK_MODEL_DIR}")
        else:
            print(f"El modelo ya está listo: {VOSK_MODEL_DIR}")
        return 0
    if args.check:
        print(f"No se encontró el modelo completo: {VOSK_MODEL_DIR}")
        return 1

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    VOSK_MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vosk_es_", dir=TMP_DIR) as temp_name:
        temp = Path(temp_name)
        archive_path = temp / f"{MODEL_NAME}.zip"
        print("Descargando modelo oficial español de Vosk (~39 MB)...")
        urllib.request.urlretrieve(MODEL_URL, archive_path)
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract(archive, temp)
        extracted = temp / MODEL_NAME
        if not _model_is_ready(extracted):
            raise RuntimeError("El archivo descargado no contiene todos los componentes esperados del modelo.")
        if VOSK_MODEL_DIR.exists():
            shutil.rmtree(VOSK_MODEL_DIR)
        shutil.move(str(extracted), str(VOSK_MODEL_DIR))
    print(f"Modelo instalado en: {VOSK_MODEL_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
