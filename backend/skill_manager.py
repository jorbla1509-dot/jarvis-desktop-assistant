from __future__ import annotations

import ast
import datetime as dt
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import BASE_DIR, PIP_CACHE_DIR, TMP_DIR

SKILLS_DIR = BASE_DIR / "skills"
REGISTRY_PATH = SKILLS_DIR / "skills_registry.json"

SkillCallable = Callable[..., Any]


def _ensure_skills_dir() -> None:
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    init_file = SKILLS_DIR / "__init__.py"
    if not init_file.exists():
        init_file.write_text("# Dynamic JARVIS Skills Package\n", encoding="utf-8")
    if not REGISTRY_PATH.exists():
        REGISTRY_PATH.write_text(json.dumps({"skills": {}}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _load_registry() -> dict[str, Any]:
    _ensure_skills_dir()
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("skills"), dict):
            return data
    except Exception:
        pass
    return {"skills": {}}


def _save_registry(data: dict[str, Any]) -> None:
    _ensure_skills_dir()
    REGISTRY_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sanitize_skill_name(raw_name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_name.strip().lower()).strip("_")
    if not cleaned:
        cleaned = "custom_skill"
    if cleaned[0].isdigit():
        cleaned = f"skill_{cleaned}"
    return cleaned


def _wrap_skill_callable(fn: SkillCallable) -> Callable[..., Awaitable[dict[str, Any]]]:
    is_coro = inspect.iscoroutinefunction(fn)

    async def _runner(**kwargs: Any) -> dict[str, Any]:
        # Strip internal event emitter if skill function does not accept 'emit'
        sig = inspect.signature(fn)
        call_kwargs = dict(kwargs)
        if "emit" not in sig.parameters:
            call_kwargs.pop("emit", None)

        if is_coro:
            res = await fn(**call_kwargs)
        else:
            import asyncio
            res = await asyncio.to_thread(fn, **call_kwargs)

        if isinstance(res, dict):
            return res
        return {"ok": True, "result": res}

    return _runner


class SkillManager:
    """Discovers, registers, installs, and hot-loads modular Python skills from the project skills directory."""

    def __init__(self) -> None:
        self._tool_functions: dict[str, SkillCallable] = {}
        self._async_wrappers: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {}
        self.reload_all_skills()

    def reload_all_skills(self) -> list[str]:
        _ensure_skills_dir()
        registry = _load_registry()
        skills_meta: dict[str, Any] = registry.setdefault("skills", {})

        self._tool_functions.clear()
        self._async_wrappers.clear()

        loaded_tools: list[str] = []
        for py_file in sorted(SKILLS_DIR.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            skill_id = py_file.stem
            meta = skills_meta.get(skill_id, {})
            if meta.get("enabled", True) is False:
                continue

            tools_in_file = self._load_skill_module(py_file)
            loaded_tools.extend(tools_in_file)

            if skill_id not in skills_meta:
                skills_meta[skill_id] = {
                    "name": skill_id,
                    "file": py_file.name,
                    "description": f"Skill cargada desde {py_file.name}",
                    "pip_packages": [],
                    "required_env_keys": [],
                    "tools": tools_in_file,
                    "enabled": True,
                    "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                }
            else:
                skills_meta[skill_id]["tools"] = tools_in_file

        _save_registry(registry)
        return loaded_tools

    def _load_skill_module(self, py_file: Path) -> list[str]:
        mod_name = f"jarvis_dynamic_skill_{py_file.stem}"
        if mod_name in sys.modules:
            del sys.modules[mod_name]

        spec = importlib.util.spec_from_file_location(mod_name, str(py_file))
        if spec is None or spec.loader is None:
            return []

        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)

        candidates: list[SkillCallable] = []
        explicit_tools = getattr(module, "SKILL_TOOLS", None)
        if isinstance(explicit_tools, (list, tuple)):
            for item in explicit_tools:
                if callable(item):
                    candidates.append(item)
        else:
            for attr_name, obj in inspect.getmembers(module, inspect.isfunction):
                if attr_name.startswith("_"):
                    continue
                if obj.__module__ == mod_name:
                    candidates.append(obj)

        loaded_names: list[str] = []
        for fn in candidates:
            tool_name = fn.__name__
            self._tool_functions[tool_name] = fn
            self._async_wrappers[tool_name] = _wrap_skill_callable(fn)
            loaded_names.append(tool_name)
        return loaded_names

    def get_tool_functions(self) -> list[SkillCallable]:
        return list(self._tool_functions.values())

    def get_async_registry(self) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
        return dict(self._async_wrappers)

    def list_registered_skills(self) -> dict[str, Any]:
        return _load_registry()

    def install_pip_packages(self, packages: list[str]) -> dict[str, Any]:
        clean_pkgs = [p.strip() for p in packages if p and p.strip()]
        if not clean_pkgs:
            return {"ok": True, "installed": [], "stdout": "", "stderr": ""}

        # Basic validation against shell injection / malformed package specs
        for pkg in clean_pkgs:
            if not re.match(r"^[a-zA-Z0-9._\-\[\]=<>!~]+$", pkg):
                return {"ok": False, "error": f"Nombre de paquete inválido: {pkg}"}

        env = os.environ.copy()
        env["PIP_CACHE_DIR"] = str(PIP_CACHE_DIR)
        env["TEMP"] = str(TMP_DIR)
        env["TMP"] = str(TMP_DIR)
        env["TMPDIR"] = str(TMP_DIR)

        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--cache-dir",
            str(PIP_CACHE_DIR),
            *clean_pkgs,
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        return {
            "ok": proc.returncode == 0,
            "installed": clean_pkgs if proc.returncode == 0 else [],
            "exit_code": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        }

    def save_and_load_skill(
        self,
        skill_name: str,
        description: str,
        skill_code: str,
        pip_packages: list[str] | None = None,
        required_env_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        safe_id = sanitize_skill_name(skill_name)
        code = skill_code.strip() + "\n"
        try:
            ast.parse(code)
        except SyntaxError as exc:
            return {"ok": False, "error": f"Error de sintaxis en el código de la skill: {exc}"}

        _ensure_skills_dir()
        target_file = SKILLS_DIR / f"{safe_id}.py"
        target_file.write_text(code, encoding="utf-8")

        try:
            loaded_tools = self._load_skill_module(target_file)
        except Exception as exc:
            return {"ok": False, "error": f"La skill se guardó en {target_file}, pero falló al importarse: {exc}"}

        if not loaded_tools:
            return {
                "ok": False,
                "error": f"El archivo {target_file} no expuso ninguna función pública ni SKILL_TOOLS.",
            }

        registry = _load_registry()
        registry.setdefault("skills", {})[safe_id] = {
            "name": safe_id,
            "file": target_file.name,
            "description": description.strip(),
            "pip_packages": [p.strip() for p in (pip_packages or []) if p.strip()],
            "required_env_keys": [k.strip() for k in (required_env_keys or []) if k.strip()],
            "tools": loaded_tools,
            "enabled": True,
            "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        _save_registry(registry)

        # Refresh full registry cleanly
        all_tools = self.reload_all_skills()
        return {
            "ok": True,
            "skill_id": safe_id,
            "skill_path": str(target_file),
            "loaded_tools": loaded_tools,
            "total_skill_tools": len(all_tools),
        }


SKILL_MANAGER = SkillManager()
