from __future__ import annotations

import asyncio
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx
import psutil
from bs4 import BeautifulSoup

from .browser_manager import (
    BROWSER_MANAGER,
    exec_browser_inspect,
    exec_browser_interact,
    exec_browser_open,
    exec_browser_tabs,
)
from .config import BASE_DIR, PIP_CACHE_DIR, TMP_DIR, WORKSPACE_DIR, get_skill_secret, set_skill_secret
from .hitl_bridge import HITL_BRIDGE
from .skill_manager import SKILL_MANAGER
from .memory_store import (
    forget_user_memory as store_forget_user_memory,
    remember_user_fact as store_remember_user_fact,
    search_user_memory as store_search_user_memory,
)
from .gui_tools import (
    exec_gui_keyboard_action,
    exec_gui_mouse_action,
    exec_gui_see_screen,
    exec_gui_window_action,
)

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

MAX_OUTPUT_CHARS = 12000

APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "bloc de notas": "notepad.exe",
    "calc": "calc.exe",
    "calculadora": "calc.exe",
    "explorer": "explorer.exe",
    "explorador": "explorer.exe",
    "explorador de archivos": "explorer.exe",
    "cmd": "cmd.exe",
    "simbolo del sistema": "cmd.exe",
    "powershell": "powershell.exe",
    "paint": "mspaint.exe",
    "taskmgr": "taskmgr.exe",
    "administrador de tareas": "taskmgr.exe",
    "control": "control.exe",
    "panel de control": "control.exe",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "spotify": "spotify:",
    "configuracion": "ms-settings:",
    "settings": "ms-settings:",
}

PROTECTED_ROOTS = {
    "c:",
    "c:\\",
    "e:",
    "e:\\",
    "c:\\windows",
    "c:\\windows\\system32",
    "c:\\program files",
    "c:\\program files (x86)",
}


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + f"\n... [salida truncada: {len(text) - limit} caracteres omitidos]", True


def _is_protected_path(path: Path) -> bool:
    normalized = str(path.resolve()).casefold().rstrip("\\/")
    protected_roots = {root.casefold().rstrip("\\/") for root in PROTECTED_ROOTS}
    if normalized in protected_roots:
        return True
    protected_trees = (
        "c:\\windows",
        "c:\\program files",
        "c:\\program files (x86)",
    )
    return any(
        normalized == tree or normalized.startswith(tree + "\\")
        for tree in protected_trees
    )


def _is_within_workspace(path: Path) -> bool:
    try:
        path.resolve().relative_to(WORKSPACE_DIR.resolve())
        return True
    except (ValueError, OSError):
        return False


def _resolve_path(raw_path: str) -> Path:
    """Resolve relative paths inside the project workspace to avoid writing to C:."""
    cleaned = raw_path.strip().strip('"').strip("'")
    p = Path(cleaned)
    if not p.is_absolute():
        p = WORKSPACE_DIR / p
    return p.resolve()


def _build_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["TEMP"] = str(TMP_DIR)
    env["TMP"] = str(TMP_DIR)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


async def _run_streaming_subprocess(
    cmd: list[str],
    cwd: Path,
    timeout_seconds: int,
    tool_name: str,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    timeout_seconds = max(5, min(int(timeout_seconds), 180))
    cwd.mkdir(parents=True, exist_ok=True)

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        env=_build_subprocess_env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []

    async def _read_stream(
        stream: asyncio.StreamReader | None,
        bucket: list[str],
        stream_label: str,
    ) -> None:
        if stream is None:
            return
        while True:
            raw_line = await stream.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            bucket.append(line)
            if emit is not None:
                await emit(
                    {
                        "type": "tool_output",
                        "tool": tool_name,
                        "stream": stream_label,
                        "line": line,
                    }
                )

    timed_out = False
    try:
        await asyncio.wait_for(
            asyncio.gather(
                _read_stream(proc.stdout, stdout_lines, "stdout"),
                _read_stream(proc.stderr, stderr_lines, "stderr"),
                proc.wait(),
            ),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        timed_out = True
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass

    stdout_text, out_trunc = _truncate("\n".join(stdout_lines))
    stderr_text, err_trunc = _truncate("\n".join(stderr_lines))

    return {
        "ok": (proc.returncode == 0) and not timed_out,
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "working_dir": str(cwd),
        "stdout": stdout_text,
        "stderr": stderr_text,
        "truncated": out_trunc or err_trunc,
    }


async def exec_run_powershell(
    command: str,
    working_dir: str = str(WORKSPACE_DIR),
    timeout_seconds: int = 60,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    cwd = _resolve_path(working_dir) if working_dir else WORKSPACE_DIR
    wrapped = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.Encoding]::UTF8; "
        f"{command}"
    )
    return await _run_streaming_subprocess(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            wrapped,
        ],
        cwd=cwd,
        timeout_seconds=timeout_seconds,
        tool_name="run_powershell",
        emit=emit,
    )


async def exec_run_python_script(
    code: str,
    script_name: str = "",
    save_script: bool = False,
    timeout_seconds: int = 60,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    keep_file = save_script or bool(script_name.strip())
    if keep_file:
        safe_name = Path(script_name.strip() or f"script_{uuid.uuid4().hex[:8]}.py").name
        if not safe_name.endswith(".py"):
            safe_name += ".py"
        script_path = WORKSPACE_DIR / safe_name
    else:
        script_path = TMP_DIR / f"_tmp_jarvis_{uuid.uuid4().hex[:8]}.py"

    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(code, encoding="utf-8")

    try:
        result = await _run_streaming_subprocess(
            [sys.executable, str(script_path)],
            cwd=WORKSPACE_DIR,
            timeout_seconds=timeout_seconds,
            tool_name="run_python_script",
            emit=emit,
        )
        result["script_path"] = str(script_path) if keep_file else "(temporal en la carpeta tmp del proyecto)"
        return result
    finally:
        if not keep_file and script_path.exists():
            try:
                script_path.unlink()
            except OSError:
                pass


def _ddg_search_sync(query: str, max_results: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    results: list[dict[str, str]] = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, region="mx-es", max_results=max_results):
            results.append(
                {
                    "title": str(item.get("title", "")),
                    "url": str(item.get("href", item.get("url", ""))),
                    "snippet": str(item.get("body", item.get("snippet", ""))),
                }
            )
    return results


async def exec_web_search(
    query: str,
    max_results: int = 6,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(max_results), 12))
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "web_search",
                "stream": "stdout",
                "line": f"Buscando en la web: {query}",
            }
        )

    try:
        results = await asyncio.to_thread(_ddg_search_sync, query, limit)
        if results:
            if emit:
                await emit(
                    {
                        "type": "tool_output",
                        "tool": "web_search",
                        "stream": "stdout",
                        "line": f"Se encontraron {len(results)} resultados.",
                    }
                )
            return {"ok": True, "query": query, "results": results}
    except Exception as exc:
        if emit:
            await emit(
                {
                    "type": "tool_output",
                    "tool": "web_search",
                    "stream": "stderr",
                    "line": f"Aviso DDGS ({exc}), usando respaldo HTML...",
                }
            )

    # Fallback: DuckDuckGo HTML endpoint
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=15.0,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        ) as client:
            resp = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            results: list[dict[str, str]] = []
            for card in soup.select(".result")[:limit]:
                title_el = card.select_one(".result__a")
                snippet_el = card.select_one(".result__snippet")
                if not title_el:
                    continue
                results.append(
                    {
                        "title": title_el.get_text(" ", strip=True),
                        "url": title_el.get("href", ""),
                        "snippet": snippet_el.get_text(" ", strip=True) if snippet_el else "",
                    }
                )
            return {"ok": True, "query": query, "results": results}
    except Exception as exc:
        return {"ok": False, "query": query, "error": str(exc), "results": []}


async def exec_fetch_webpage(
    url: str,
    max_chars: int = 8000,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        return {"ok": False, "error": "La URL debe iniciar con http:// o https://"}

    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "fetch_webpage",
                "stream": "stdout",
                "line": f"Extrayendo contenido de: {url}",
            }
        )

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=18.0,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
            },
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()

        content_type = resp.headers.get("content-type", "").lower()
        if "html" not in content_type and "xml" not in content_type:
            text, truncated = _truncate(resp.text, min(max_chars, MAX_OUTPUT_CHARS))
            return {
                "ok": True,
                "url": url,
                "final_url": str(resp.url),
                "status_code": resp.status_code,
                "title": content_type,
                "content": text,
                "truncated": truncated,
            }

        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""

        for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
            tag.decompose()

        raw_lines = [line.strip() for line in soup.get_text("\n").splitlines()]
        clean_text = "\n".join(line for line in raw_lines if line)
        text, truncated = _truncate(clean_text, max(500, min(int(max_chars), MAX_OUTPUT_CHARS)))

        if emit:
            await emit(
                {
                    "type": "tool_output",
                    "tool": "fetch_webpage",
                    "stream": "stdout",
                    "line": f"Pagina leida ({resp.status_code}): {title or str(resp.url)} [{len(text)} chars]",
                }
            )

        return {
            "ok": True,
            "url": url,
            "final_url": str(resp.url),
            "status_code": resp.status_code,
            "title": title,
            "content": text,
            "truncated": truncated,
        }
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}


async def exec_open_application(
    target: str,
    arguments: str = "",
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    raw = target.strip()
    mapped = APP_ALIASES.get(raw.lower(), raw)

    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "open_application",
                "stream": "stdout",
                "line": f"Abriendo: {mapped} {arguments}".strip(),
            }
        )

    def _launch() -> dict[str, Any]:
        # URLs, Windows URI protocols (ms-settings:, spotify:), or plain files/folders without args
        if (
            mapped.startswith(("http://", "https://"))
            or (":" in mapped and "\\" not in mapped and "/" not in mapped)
            or (not arguments and Path(mapped).exists())
        ):
            os.startfile(mapped)  # type: ignore[attr-defined]
            return {"ok": True, "launched": mapped, "method": "os.startfile"}

        resolved = shutil.which(mapped)
        cmd_list = [resolved or mapped]
        if arguments.strip():
            cmd_list.extend(shlex.split(arguments, posix=False))

        try:
            proc = subprocess.Popen(
                cmd_list,
                cwd=str(WORKSPACE_DIR),
                env=_build_subprocess_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {"ok": True, "launched": cmd_list, "pid": proc.pid}
        except FileNotFoundError:
            # Fallback to Windows shell start for App Paths registered in Registry
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "", mapped, *shlex.split(arguments, posix=False)]
                if arguments.strip()
                else ["cmd.exe", "/c", "start", "", mapped],
                cwd=str(WORKSPACE_DIR),
                env=_build_subprocess_env(),
            )
            return {"ok": True, "launched": mapped, "method": "cmd start"}

    try:
        return await asyncio.to_thread(_launch)
    except Exception as exc:
        return {"ok": False, "target": raw, "error": str(exc)}


async def exec_manage_files_folders(
    action: str,
    path: str = str(WORKSPACE_DIR),
    destination: str = "",
    content: str = "",
    pattern: str = "*",
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    act = action.strip().lower()
    target_path = _resolve_path(path) if path.strip() else WORKSPACE_DIR

    if act == "delete" and _is_protected_path(target_path):
        return {"ok": False, "action": act, "path": str(target_path),
                "error": "Ruta crítica del sistema protegida; no se permite eliminarla."}

    if act == "delete" and not _is_within_workspace(target_path):
        approved = await HITL_BRIDGE.request_action_approval(
            "borrar un archivo o carpeta fuera del workspace",
            str(target_path),
        )
        if not approved:
            return {"ok": False, "action": act, "path": str(target_path),
                    "error": "La acción se canceló porque no se obtuvo aprobación explícita."}

    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "manage_files_folders",
                "stream": "stdout",
                "line": f"[{act}] {target_path}",
            }
        )

    def _run_fs() -> dict[str, Any]:
        if act == "list":
            if not target_path.exists():
                return {"ok": False, "error": f"No existe la ruta: {target_path}"}
            if not target_path.is_dir():
                return {"ok": False, "error": f"No es una carpeta: {target_path}"}
            entries = []
            for entry in sorted(target_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:150]:
                stat = entry.stat()
                entries.append(
                    {
                        "name": entry.name,
                        "type": "dir" if entry.is_dir() else "file",
                        "size_bytes": 0 if entry.is_dir() else stat.st_size,
                    }
                )
            return {"ok": True, "path": str(target_path), "count": len(entries), "entries": entries}

        if act == "mkdir":
            target_path.mkdir(parents=True, exist_ok=True)
            return {"ok": True, "created": str(target_path)}

        if act == "read":
            if not target_path.is_file():
                return {"ok": False, "error": f"Archivo no encontrado: {target_path}"}
            text = target_path.read_text(encoding="utf-8", errors="replace")
            truncated_text, truncated = _truncate(text, MAX_OUTPUT_CHARS)
            return {"ok": True, "path": str(target_path), "content": truncated_text, "truncated": truncated}

        if act in {"write", "append"}:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if act == "append" and target_path.exists():
                with target_path.open("a", encoding="utf-8") as f:
                    f.write(content)
            else:
                target_path.write_text(content, encoding="utf-8")
            return {"ok": True, "path": str(target_path), "bytes_written": len(content.encode("utf-8"))}

        if act in {"move", "copy"}:
            if not destination.strip():
                return {"ok": False, "error": "Se requiere 'destination' para mover o copiar."}
            dest_path = _resolve_path(destination)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            if act == "move":
                shutil.move(str(target_path), str(dest_path))
            else:
                if target_path.is_dir():
                    shutil.copytree(target_path, dest_path, dirs_exist_ok=True)
                else:
                    shutil.copy2(target_path, dest_path)
            return {"ok": True, "action": act, "source": str(target_path), "destination": str(dest_path)}

        if act == "delete":
            normalized = str(target_path).lower().rstrip("\\/")
            if _is_protected_path(target_path) or len(normalized) <= 3:
                return {"ok": False, "error": f"Ruta protegida, no se permite eliminar: {target_path}"}
            if not target_path.exists():
                return {"ok": False, "error": f"No existe: {target_path}"}
            if target_path.is_dir():
                shutil.rmtree(target_path)
            else:
                target_path.unlink()
            return {"ok": True, "deleted": str(target_path)}

        if act == "search":
            if not target_path.exists():
                return {"ok": False, "error": f"No existe la carpeta base: {target_path}"}
            matches = [str(p) for p in target_path.rglob(pattern or "*")][:100]
            return {"ok": True, "base": str(target_path), "pattern": pattern, "matches": matches}

        if act == "info":
            if not target_path.exists():
                return {"ok": False, "error": f"No existe: {target_path}"}
            st = target_path.stat()
            return {
                "ok": True,
                "path": str(target_path),
                "is_dir": target_path.is_dir(),
                "size_bytes": st.st_size,
                "modified_ts": st.st_mtime,
            }

        if act == "open_in_explorer":
            if not target_path.exists():
                return {"ok": False, "error": f"No existe: {target_path}"}
            if target_path.is_file():
                subprocess.Popen(["explorer.exe", "/select,", str(target_path)])
            else:
                subprocess.Popen(["explorer.exe", str(target_path)])
            return {"ok": True, "opened": str(target_path)}

        return {"ok": False, "error": f"Accion no soportada: {action}"}

    try:
        return await asyncio.to_thread(_run_fs)
    except Exception as exc:
        return {"ok": False, "action": act, "path": str(target_path), "error": str(exc)}


def get_system_status_sync() -> dict[str, Any]:
    cpu_percent = psutil.cpu_percent(interval=0.25)
    cpu_freq = psutil.cpu_freq()
    vm = psutil.virtual_memory()

    disks: list[dict[str, Any]] = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            disks.append(
                {
                    "drive": part.device.rstrip("\\"),
                    "mountpoint": part.mountpoint,
                    "fstype": part.fstype,
                    "total_gb": round(usage.total / (1024**3), 2),
                    "used_gb": round(usage.used / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                    "percent": usage.percent,
                }
            )
        except (PermissionError, OSError):
            continue

    top_processes: list[dict[str, Any]] = []
    procs = []
    for proc in psutil.process_iter(["pid", "name", "memory_percent", "cpu_percent"]):
        try:
            info = proc.info
            procs.append(info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda x: x.get("memory_percent") or 0.0, reverse=True)
    for p in procs[:6]:
        top_processes.append(
            {
                "pid": p.get("pid"),
                "name": p.get("name"),
                "ram_percent": round(float(p.get("memory_percent") or 0.0), 2),
            }
        )

    battery = None
    try:
        bat = psutil.sensors_battery()
        if bat is not None:
            battery = {
                "percent": round(bat.percent, 1),
                "power_plugged": bat.power_plugged,
            }
    except Exception:
        battery = None

    uptime_seconds = int(time.time() - psutil.boot_time())
    hours, rem = divmod(uptime_seconds, 3600)
    minutes, _ = divmod(rem, 60)

    return {
        "ok": True,
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "uptime": f"{hours}h {minutes}m",
        "cpu": {
            "percent": cpu_percent,
            "cores_logical": psutil.cpu_count(logical=True),
            "cores_physical": psutil.cpu_count(logical=False),
            "freq_mhz": round(cpu_freq.current, 0) if cpu_freq else None,
        },
        "ram": {
            "total_gb": round(vm.total / (1024**3), 2),
            "used_gb": round(vm.used / (1024**3), 2),
            "available_gb": round(vm.available / (1024**3), 2),
            "percent": vm.percent,
        },
        "disks": disks,
        "battery": battery,
        "top_processes": top_processes,
    }


async def exec_get_system_status(emit: EventEmitter | None = None) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "get_system_status",
                "stream": "stdout",
                "line": "Recopilando telemetria de CPU, RAM y discos...",
            }
        )
    return await asyncio.to_thread(get_system_status_sync)


async def exec_solicitar_e_instalar_skill(
    skill_name: str,
    description: str,
    skill_code: str,
    pip_packages: list[str] | None = None,
    required_env_keys: list[str] | None = None,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    pkgs = [p.strip() for p in (pip_packages or []) if p and p.strip()]
    env_keys = [k.strip() for k in (required_env_keys or []) if k and k.strip()]

    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "solicitar_e_instalar_skill",
                "stream": "stdout",
                "line": f"Solicitando visto bueno para instalar skill '{skill_name}' (paquetes: {pkgs or 'ninguno'})...",
            }
        )

    approved = await HITL_BRIDGE.request_skill_approval(skill_name, description, pkgs, env_keys)
    if not approved:
        return {
            "ok": False,
            "approved": False,
            "skill_name": skill_name,
            "error": "El usuario no aprobó la instalación de la nueva skill.",
        }

    if pkgs:
        if emit:
            await emit(
                {
                    "type": "tool_output",
                    "tool": "solicitar_e_instalar_skill",
                    "stream": "stdout",
                    "line": f"Instalando paquetes en {BASE_DIR / 'venv'} (caché {PIP_CACHE_DIR}): {', '.join(pkgs)}",
                }
            )
        pip_res = await asyncio.to_thread(SKILL_MANAGER.install_pip_packages, pkgs)
        if not pip_res.get("ok"):
            return {
                "ok": False,
                "approved": True,
                "step": "pip_install",
                "error": f"Error instalando paquetes {pkgs}: {pip_res.get('stderr') or pip_res.get('error')}",
                "pip_result": pip_res,
            }

    save_res = await asyncio.to_thread(
        SKILL_MANAGER.save_and_load_skill,
        skill_name,
        description,
        skill_code,
        pkgs,
        env_keys,
    )
    if not save_res.get("ok"):
        return {
            "ok": False,
            "approved": True,
            "step": "save_and_load_skill",
            "error": save_res.get("error", "No se pudo guardar o cargar la skill."),
        }

    missing_keys = [k for k in env_keys if not get_skill_secret(k)]
    return {
        "ok": True,
        "approved": True,
        "skill_id": save_res["skill_id"],
        "skill_path": save_res["skill_path"],
        "installed_packages": pkgs,
        "loaded_tools": save_res["loaded_tools"],
        "missing_env_keys": missing_keys,
        "message": (
            f"Skill '{save_res['skill_id']}' instalada y cargada correctamente. "
            f"Herramientas disponibles de inmediato: {save_res['loaded_tools']}."
        ),
    }


async def exec_gestionar_credencial_skill(
    action: str,
    key_name: str = "",
    description: str = "",
    login_url: str = "",
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    act = action.strip().lower()

    if act == "check":
        if not key_name.strip():
            return {"ok": False, "error": "Se requiere 'key_name' para verificar la credencial."}
        exists = bool(get_skill_secret(key_name))
        return {"ok": True, "action": "check", "key_name": key_name.strip(), "exists": exists}

    if act == "request_secret":
        if not key_name.strip():
            return {"ok": False, "error": "Se requiere 'key_name' para solicitar la credencial."}
        if get_skill_secret(key_name):
            return {"ok": True, "action": "request_secret", "key_name": key_name.strip(), "already_exists": True}
        if emit:
            await emit(
                {
                    "type": "tool_output",
                    "tool": "gestionar_credencial_skill",
                    "stream": "stdout",
                    "line": f"Solicitando credencial '{key_name}' para guardarla en el archivo .env del proyecto...",
                }
            )
        secret_val = await HITL_BRIDGE.request_credential(
            key_name.strip(),
            description.strip() or f"Ingresa la clave o token para {key_name.strip()}",
        )
        if not secret_val:
            return {
                "ok": False,
                "action": "request_secret",
                "key_name": key_name.strip(),
                "error": "El usuario canceló o no ingresó la credencial.",
            }
        set_skill_secret(key_name.strip(), secret_val)
        return {
            "ok": True,
            "action": "request_secret",
            "key_name": key_name.strip(),
            "saved": True,
            "message": f"Credencial '{key_name.strip()}' guardada de forma segura en el archivo .env del proyecto.",
        }

    if act == "open_login":
        if not login_url.strip():
            return {"ok": False, "error": "Se requiere 'login_url' para abrir el inicio de sesión."}
        res = await asyncio.to_thread(BROWSER_MANAGER.open_url, login_url.strip(), "", True)
        res["message"] = (
            f"Ventana de inicio de sesión abierta en el navegador persistente ({BASE_DIR / 'perfil_navegador'}): {login_url}. "
            "Indícale al usuario que inicie sesión en la ventana abierta y te avise cuando termine."
        )
        return res

    return {"ok": False, "error": f"Accion no soportada en gestionar_credencial_skill: {action}"}


async def exec_remember_user_fact(
    content: str,
    category: str = "preference",
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    if emit:
        await emit({"type": "tool_output", "tool": "remember_user_fact", "stream": "stdout",
                    "line": "Guardando un recuerdo personal solicitado en la memoria local..."})
    return await asyncio.to_thread(store_remember_user_fact, content, category)


async def exec_search_user_memory(
    query: str = "",
    category: str = "",
    limit: int = 8,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(store_search_user_memory, query, category, limit)


async def exec_forget_user_memory(
    memory_id: int,
    emit: EventEmitter | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(store_forget_user_memory, memory_id)


def remember_user_fact(content: str, category: str = "preference") -> dict[str, Any]:
    """Guarda en una base SQLite local un dato que el usuario pidió explícitamente recordar.

    No guardes contraseñas, claves API, tokens ni datos sensibles.
    Args:
        content: Preferencia, instrucción personal o dato de proyecto que el usuario pidió recordar.
        category: Categoría breve: preference, project, personal u other.
    """
    raise NotImplementedError


def search_user_memory(query: str = "", category: str = "", limit: int = 8) -> dict[str, Any]:
    """Busca recuerdos explícitos del usuario almacenados solo en este equipo.

    Args:
        query: Palabras clave del recuerdo que se quiere consultar; vacío devuelve los más recientes.
        category: Filtro opcional por categoría.
        limit: Máximo de resultados, entre 1 y 20.
    """
    raise NotImplementedError


def forget_user_memory(memory_id: int) -> dict[str, Any]:
    """Olvida permanentemente un recuerdo local usando el id devuelto por search_user_memory.

    Args:
        memory_id: Id del recuerdo que el usuario solicitó borrar.
    """
    raise NotImplementedError


# --- Agent Tool Declaration Stubs (Schemas converted to Groq/OpenAI function calls) ---

def run_powershell(command: str, working_dir: str = str(WORKSPACE_DIR), timeout_seconds: int = 60) -> dict[str, Any]:
    """Ejecuta un comando de PowerShell en la PC Windows del usuario.

    Usa el workspace del proyecto como directorio por defecto para evitar llenar el disco C:.
    Args:
        command: Comando o script de PowerShell a ejecutar.
        working_dir: Carpeta de trabajo (por defecto el workspace del proyecto).
        timeout_seconds: Tiempo maximo en segundos (entre 5 y 180).
    """
    raise NotImplementedError


def run_python_script(
    code: str,
    script_name: str = "",
    save_script: bool = False,
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    """Ejecuta un script de Python en el entorno virtual de JARVIS.

    Args:
        code: Codigo fuente Python completo a ejecutar.
        script_name: Nombre opcional del archivo (ej. reporte.py) para guardarlo en el workspace del proyecto.
        save_script: Si es True, conserva el archivo en el workspace del proyecto.
        timeout_seconds: Tiempo maximo en segundos (entre 5 y 180).
    """
    raise NotImplementedError


def web_search(query: str, max_results: int = 6) -> dict[str, Any]:
    """Busca informacion actualizada en internet usando DuckDuckGo.

    Args:
        query: Consulta de busqueda en lenguaje natural o palabras clave.
        max_results: Cantidad maxima de resultados (1 a 12).
    """
    raise NotImplementedError


def fetch_webpage(url: str, max_chars: int = 8000) -> dict[str, Any]:
    """Descarga y extrae el texto legible de una pagina web dada su URL.

    Args:
        url: Direccion web completa que inicie con http:// o https://.
        max_chars: Maximo de caracteres de texto a extraer.
    """
    raise NotImplementedError


def open_application(target: str, arguments: str = "") -> dict[str, Any]:
    """Abre un programa de Windows, archivo, carpeta o URL en el navegador.

    Args:
        target: Nombre del programa (ej. notepad, calc, chrome, explorer, vscode, spotify), ruta o URL.
        arguments: Argumentos opcionales para pasar al programa.
    """
    raise NotImplementedError


def manage_files_folders(
    action: str,
    path: str = str(WORKSPACE_DIR),
    destination: str = "",
    content: str = "",
    pattern: str = "*",
) -> dict[str, Any]:
    """Gestiona archivos y carpetas en la PC, dentro del workspace del proyecto por defecto.

    Args:
        action: Una de: list, mkdir, read, write, append, move, copy, delete, search, info, open_in_explorer.
        path: Ruta del archivo o carpeta (rutas relativas se resuelven en el workspace del proyecto).
        destination: Ruta destino (requerida para move y copy).
        content: Contenido de texto (para write y append).
        pattern: Patron glob para search (ej. *.py).
    """
    raise NotImplementedError


def get_system_status() -> dict[str, Any]:
    """Obtiene el estado en tiempo real del sistema: CPU, memoria RAM, espacio en discos (C:, E:, etc.), procesos principales y bateria."""
    raise NotImplementedError


def gui_see_screen(
    annotate_grid: bool = True,
    region_x: int | None = None,
    region_y: int | None = None,
    region_w: int | None = None,
    region_h: int | None = None,
) -> dict[str, Any]:
    """Toma una captura de la pantalla actual de Windows para ver ventanas abiertas, botones y coordenadas exactas (x, y).

    Args:
        annotate_grid: Si es True, dibuja una cuadricula discreta con coordenadas reales x, y sobre la imagen vista por JARVIS.
        region_x: Coordenada X opcional para capturar solo una region.
        region_y: Coordenada Y opcional para capturar solo una region.
        region_w: Ancho opcional de la region.
        region_h: Alto opcional de la region.
    """
    raise NotImplementedError


def gui_mouse_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    drag_to_x: int | None = None,
    drag_to_y: int | None = None,
    scroll_amount: int = 0,
    duration: float = 0.2,
) -> dict[str, Any]:
    """Mueve el raton, hace clics, arrastra o hace scroll en Windows (protegido por failsafe en esquina superior izquierda).

    Args:
        action: Una de: move, click, double_click, right_click, drag, scroll.
        x: Coordenada horizontal en pixeles reales de pantalla.
        y: Coordenada vertical en pixeles reales de pantalla.
        button: Boton del raton: left, right, middle.
        clicks: Numero de clics (para action=click).
        drag_to_x: Coordenada X destino (para action=drag).
        drag_to_y: Coordenada Y destino (para action=drag).
        scroll_amount: Cantidad de scroll (positivo arriba, negativo abajo).
        duration: Duracion del movimiento en segundos.
    """
    raise NotImplementedError


def gui_keyboard_action(
    action: str,
    text: str = "",
    key: str = "",
    keys: list[str] | None = None,
    press_enter: bool = False,
) -> dict[str, Any]:
    """Escribe texto (incluyendo acentos y ñ) o pulsa teclas y atajos de teclado en la ventana activa de Windows.

    Args:
        action: Una de: type_text, press_key, hotkey.
        text: Texto completo a escribir (cuando action=type_text).
        key: Nombre de tecla individual (ej. enter, tab, escape, win, backspace).
        keys: Lista de teclas para atajo simultaneo (ej. ["ctrl", "c"], ["alt", "tab"], ["win", "d"]).
        press_enter: Si es True, presiona Enter despues de escribir el texto.
    """
    raise NotImplementedError


def gui_window_action(action: str, title_query: str = "") -> dict[str, Any]:
    """Lista, enfoca, minimiza, maximiza, restaura o cierra ventanas abiertas en Windows.

    Args:
        action: Una de: list, focus, minimize, maximize, restore, close.
        title_query: Parte del titulo de la ventana (requerido excepto en list).
    """
    raise NotImplementedError


def browser_open(url: str, use_cdp_url: str = "", include_screenshot: bool = True) -> dict[str, Any]:
    """Abre una URL en el navegador persistente de JARVIS (Playwright en el perfil local del proyecto) conservando sesiones como Gmail, Facebook o Gumroad.

    Args:
        url: Direccion web (ej. https://mail.google.com, https://www.facebook.com, https://gumroad.com).
        use_cdp_url: URL CDP opcional si se desea conectar a un Chrome ya abierto (ej. http://127.0.0.1:9222).
        include_screenshot: Si es True, devuelve captura visual de la pagina cargada.
    """
    raise NotImplementedError


def browser_inspect(include_screenshot: bool = True) -> dict[str, Any]:
    """Inspecciona la pagina web activa en el navegador Playwright: lee texto, elementos clicables/formularios y captura imagen."""
    raise NotImplementedError


def browser_interact(
    action: str,
    selector: str = "",
    text: str = "",
    key: str = "",
    timeout_ms: int = 10000,
    include_screenshot: bool = True,
) -> dict[str, Any]:
    """Interactua con la pagina web abierta en Playwright (clic, llenar campos, escribir, presionar tecla, scroll, atras, recargar).

    Args:
        action: Una de: click, fill, type, press, scroll, back, reload, wait.
        selector: Selector CSS de Playwright del elemento (obtenido de browser_open/browser_inspect).
        text: Texto a escribir/rellenar o texto visible del boton a clicar cuando no se pasa selector.
        key: Tecla para action=press (ej. Enter, Tab, Escape).
        timeout_ms: Tiempo de espera en milisegundos.
        include_screenshot: Si es True, captura vista actualizada tras la accion.
    """
    raise NotImplementedError


def browser_tabs(action: str, index: int = 0, url: str = "") -> dict[str, Any]:
    """Administra las pestanas del navegador persistente Playwright.

    Args:
        action: Una de: list, new, switch, close.
        index: Indice de la pestana (para switch o close).
        url: URL opcional a abrir cuando action=new.
    """
    raise NotImplementedError


def solicitar_e_instalar_skill(
    skill_name: str,
    description: str,
    skill_code: str,
    pip_packages: list[str] | None = None,
    required_env_keys: list[str] | None = None,
) -> dict[str, Any]:
    """Pide visto bueno al usuario e instala paquetes en el entorno virtual + guarda y activa una skill en la carpeta skills del proyecto.

    Args:
        skill_name: Identificador corto en snake_case para la nueva habilidad (ej. pdf_to_docx, notion_connector).
        description: Explicacion clara en espanol para el usuario de que hace la skill y que instalara.
        skill_code: Codigo Python completo de la skill con funciones publicas tipadas, docstrings y retornando un dict; puede usar get_skill_secret(key) de backend.config.
        pip_packages: Lista opcional de paquetes PyPI a instalar en el entorno virtual del proyecto.
        required_env_keys: Lista opcional de nombres de variables .env requeridas (ej. ['NOTION_TOKEN']).
    """
    raise NotImplementedError


def gestionar_credencial_skill(
    action: str,
    key_name: str = "",
    description: str = "",
    login_url: str = "",
) -> dict[str, Any]:
    """Verifica, solicita y guarda credenciales en el archivo .env del proyecto o abre inicio de sesion en el navegador persistente para nuevas skills.

    Args:
        action: Una de: check (verifica si existe en .env), request_secret (pide clave/token al usuario y la guarda en el archivo .env del proyecto), open_login (abre URL en el perfil local del navegador para iniciar sesion).
        key_name: Nombre de la variable en el archivo .env del proyecto (ej. NOTION_TOKEN, STRIPE_API_KEY).
        description: Explicacion clara para el usuario de que credencial se necesita y donde obtenerla.
        login_url: URL de inicio de sesion (requerida cuando action=open_login).
    """
    raise NotImplementedError


TOOL_DECLARATIONS = [
    run_powershell,
    run_python_script,
    web_search,
    fetch_webpage,
    open_application,
    manage_files_folders,
    get_system_status,
    gui_see_screen,
    gui_mouse_action,
    gui_keyboard_action,
    gui_window_action,
    browser_open,
    browser_inspect,
    browser_interact,
    browser_tabs,
    solicitar_e_instalar_skill,
    gestionar_credencial_skill,
    remember_user_fact,
    search_user_memory,
    forget_user_memory,
]

ASYNC_TOOL_REGISTRY: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "run_powershell": exec_run_powershell,
    "run_python_script": exec_run_python_script,
    "web_search": exec_web_search,
    "fetch_webpage": exec_fetch_webpage,
    "open_application": exec_open_application,
    "manage_files_folders": exec_manage_files_folders,
    "get_system_status": exec_get_system_status,
    "gui_see_screen": exec_gui_see_screen,
    "gui_mouse_action": exec_gui_mouse_action,
    "gui_keyboard_action": exec_gui_keyboard_action,
    "gui_window_action": exec_gui_window_action,
    "browser_open": exec_browser_open,
    "browser_inspect": exec_browser_inspect,
    "browser_interact": exec_browser_interact,
    "browser_tabs": exec_browser_tabs,
    "solicitar_e_instalar_skill": exec_solicitar_e_instalar_skill,
    "gestionar_credencial_skill": exec_gestionar_credencial_skill,
    "remember_user_fact": exec_remember_user_fact,
    "search_user_memory": exec_search_user_memory,
    "forget_user_memory": exec_forget_user_memory,
}
