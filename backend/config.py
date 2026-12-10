from __future__ import annotations

import os
from pathlib import Path
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = BASE_DIR / "workspace"
TMP_DIR = BASE_DIR / "tmp"
LOGS_DIR = BASE_DIR / "logs"
FRONTEND_DIR = BASE_DIR / "frontend"
BROWSER_PROFILE_DIR = BASE_DIR / "perfil_navegador"
VOSK_MODEL_DIR = Path(os.environ.get("JARVIS_VOSK_MODEL_DIR", str(BASE_DIR / "models" / "vosk-model-small-es-0.42")))
PLAYWRIGHT_BROWSERS_DIR = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(BASE_DIR.parent / "playwright_browsers")))
PIP_CACHE_DIR = Path(os.environ.get("PIP_CACHE_DIR", str(BASE_DIR.parent / "pip_cache")))

# Check both .env and .env.txt (in case Windows Explorer hides file extensions)
ENV_FILE = BASE_DIR / ".env"
ENV_TXT_FILE = BASE_DIR / ".env.txt"

# Keep runtime data and caches outside the source tree by default.
for _dir in (WORKSPACE_DIR, TMP_DIR, LOGS_DIR, BROWSER_PROFILE_DIR, PLAYWRIGHT_BROWSERS_DIR, PIP_CACHE_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

os.environ["TEMP"] = str(TMP_DIR)
os.environ["TMP"] = str(TMP_DIR)
os.environ["TMPDIR"] = str(TMP_DIR)
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(PLAYWRIGHT_BROWSERS_DIR)
os.environ["PIP_CACHE_DIR"] = str(PIP_CACHE_DIR)


def _read_env_file_direct(path: Path) -> dict[str, str]:
    """Parse key=value pairs directly (handles UTF-8 BOM, quotes, and spaces)."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    try:
        raw_vals = dotenv_values(path)
        for k, v in raw_vals.items():
            if k and v is not None:
                parsed[k.strip()] = v.strip()
    except Exception:
        pass
    try:
        for raw_line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and (key not in parsed or not parsed[key]):
                parsed[key] = val
    except Exception:
        pass
    return parsed


def _load_jarvis_env() -> None:
    """Load E:\\Jarvis\\.env (or .env.txt if Windows hid extensions) cleanly."""
    for candidate in (ENV_FILE, ENV_TXT_FILE):
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate, override=False)
            for k, v in _read_env_file_direct(candidate).items():
                if v and not os.environ.get(k, "").strip():
                    os.environ[k] = v


_load_jarvis_env()

def _get_local_host() -> str:
    host = os.environ.get("JARVIS_HOST", "127.0.0.1").strip().lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("JARVIS_HOST solo admite 127.0.0.1 o localhost para mantener la consola fuera de la red.")
    return host


HOST = _get_local_host()
PORT = int(os.environ.get("JARVIS_PORT", "8000"))

DEFAULT_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"
VISION_MODEL = (
    os.environ.get("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip()
    or "meta-llama/llama-4-scout-17b-16e-instruct"
)
MODEL_CANDIDATES = list(
    dict.fromkeys(
        [
            DEFAULT_MODEL,
            "llama-3.3-70b-versatile",
            VISION_MODEL,
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
        ]
    )
)

TTS_VOICE = os.environ.get("JARVIS_TTS_VOICE", "es-MX-JorgeNeural")


def _get_key_from_files(key_name: str) -> str:
    for candidate in (ENV_FILE, ENV_TXT_FILE):
        vals = _read_env_file_direct(candidate)
        val = vals.get(key_name, "").strip()
        if val:
            os.environ[key_name] = val
            return val
    return os.environ.get(key_name, "").strip()


def get_groq_api_key() -> str:
    """Return GROQ_API_KEY from E:\\Jarvis\\.env (or .env.txt / process env)."""
    return _get_key_from_files("GROQ_API_KEY")


def get_api_key() -> str:
    """Return primary API key (Groq Cloud)."""
    return get_groq_api_key()


def get_skill_secret(key_name: str) -> str:
    """Read any connector API key or token from E:\\Jarvis\\.env (or .env.txt / process env)."""
    cleaned_key = key_name.strip()
    if not cleaned_key:
        return ""
    return _get_key_from_files(cleaned_key)


def set_skill_secret(key_name: str, secret_value: str) -> None:
    """Persist any connector API key or token securely into E:\\Jarvis\\.env."""
    save_api_key(secret_value, key_name=key_name.strip())


def save_api_key(api_key: str, key_name: str = "GROQ_API_KEY") -> None:
    """Persist API key into E:\\Jarvis\\.env and current process env."""
    cleaned = api_key.strip()
    os.environ[key_name] = cleaned

    lines: list[str] = []
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()

    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.strip().startswith(f"{key_name}="):
            new_lines.append(f"{key_name}={cleaned}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.insert(0, f"{key_name}={cleaned}")

    ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
