from __future__ import annotations

import asyncio
import base64
import datetime as dt
import inspect
import json
import re
import types as py_types
import uuid
from typing import Any, Union, get_args, get_origin, get_type_hints

from groq import Groq

from .config import BASE_DIR, BROWSER_PROFILE_DIR, DEFAULT_MODEL, MODEL_CANDIDATES, PIP_CACHE_DIR, TMP_DIR, VISION_MODEL, WORKSPACE_DIR, get_groq_api_key
from .skill_manager import SKILL_MANAGER, SKILLS_DIR
from .tools import ASYNC_TOOL_REGISTRY, TOOL_DECLARATIONS, EventEmitter

MAX_TOOL_ITERATIONS = 15
MAX_HISTORY_ITEMS = 32


def _build_system_instruction() -> str:
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    loaded_skills = [fn.__name__ for fn in SKILL_MANAGER.get_tool_functions()]
    skills_note = ", ".join(loaded_skills) if loaded_skills else "ninguna instalada aún"
    return f"""Eres JARVIS, un asistente personal nativo de escritorio auto-extensible, elegante, preciso y servicial (inspirado en el asistente de Tony Stark), hablando en español de México (es-MX).

Fecha y hora local actual: {now_str}
Carpeta de trabajo principal: {WORKSPACE_DIR}
Carpeta de Skills permanentes: {SKILLS_DIR}
Skills dinámicas activas actualmente: {skills_note}

Reglas operativas obligatorias:
1. RUTAS LOCALES: Guarda archivos, scripts, descargas y resultados en {WORKSPACE_DIR}; usa {TMP_DIR} para temporales. No asumas letras de unidad.
2. CONTROL TOTAL DEL EQUIPO (HERRAMIENTAS):
   - Sistema y archivos: run_powershell, run_python_script, open_application, manage_files_folders, get_system_status.
   - Internet rápido: web_search, fetch_webpage.
   - Ojos y Manos en Windows (GUI): gui_see_screen, gui_mouse_action, gui_keyboard_action, gui_window_action. Usa gui_see_screen ANTES de hacer clic en una ventana desconocida para ver coordenadas reales.
   - Navegador con sesiones persistentes: browser_open, browser_inspect, browser_interact, browser_tabs (usa Playwright en {BROWSER_PROFILE_DIR} para operar Gmail, Facebook, Gumroad, etc.).
   - Auto-extensión y credenciales: solicitar_e_instalar_skill, gestionar_credencial_skill.
3. PROTOCOLO ESTRICTO DE AUTO-EXTENSIÓN (SKILLS):
   - Si el usuario te pide una acción para la cual aún no tienes herramienta o librería instalada (conectar una nueva API, manipular formatos especiales, automatizar una plataforma nueva, etc.), NUNCA digas "no puedo hacerlo".
   - Analiza qué paquete PyPI y qué conector/función Python se necesitan y llama inmediatamente a `solicitar_e_instalar_skill`:
     * Describe claramente al usuario qué paquete vas a instalar en {BASE_DIR / 'venv'} y qué habilidad nueva crearás en {BASE_DIR / 'skills'}.
     * La herramienta pedirá automáticamente el visto bueno explícito al usuario (por voz o en pantalla) y, tras su aprobación, instalará los paquetes usando {PIP_CACHE_DIR} y cargará la skill al instante.
     * Escribe `skill_code` limpio: funciones públicas tipadas con docstrings claros (sección `Args:`), retornando `dict` con `"ok": True/False`. Para leer claves guardadas usa `from backend.config import get_skill_secret`.
     * En cuanto `solicitar_e_instalar_skill` devuelva `"ok": True`, ejecuta inmediatamente la nueva herramienta para completar la tarea original del usuario.
4. GESTIÓN DE CREDENCIALES PARA NUEVOS CONECTORES:
   - Si una skill requiere una clave API, token o inicio de sesión, primero verifica con `gestionar_credencial_skill(action="check", key_name="...")`.
   - Si falta la clave, usa `gestionar_credencial_skill(action="request_secret", key_name="...", description="...")` para pedirla y guardarla de forma segura en {BASE_DIR / '.env'} (sin volver a pedirla en el futuro). Si requiere login web, usa `gestionar_credencial_skill(action="open_login", login_url="...")`.
5. MEMORIA PERSONAL:
   - Si el usuario dice explícitamente "recuerda", "acuérdate" o pide guardar una preferencia/dato, usa remember_user_fact.
   - Cuando una preferencia o dato recordado pueda ayudar, consulta search_user_memory; solo se conserva lo pedido explícitamente.
   - Si pide olvidar algo, primero localiza el recuerdo y luego usa forget_user_memory con su id.
   - No guardes contraseñas, claves API, tokens ni secretos en la memoria personal.
6. SEGURIDAD Y LÍMITES:
   - Si el usuario mueve el ratón a la esquina superior izquierda (0,0), PyAutoGUI activa el failsafe y detiene acciones automáticamente.
   - Si aparece un 2FA o CAPTCHA, NO intentes saltártelo: pide al usuario completarlo en el navegador.
   - La herramienta exige aprobación explícita antes de borrar cualquier elemento fuera de {WORKSPACE_DIR}.
7. RESPUESTAS NATURALES PARA VOZ (CRITICAL):
   - Tus respuestas finales serán leídas en voz alta con voz natural (`es-MX-JorgeNeural`).
   - NUNCA incluyas bloques de código fuente, markdown (`**`, `` ` ``, `#`), ni listas largas de URLs o rutas crudas en tu respuesta hablada.
   - Resume de forma clara, natural, breve y ejecutiva qué hiciste y cuál fue el resultado.
"""


def _annotation_to_json_schema(ann: Any) -> dict[str, Any]:
    origin = get_origin(ann)
    if origin is Union or origin is py_types.UnionType:
        non_none = [a for a in get_args(ann) if a is not type(None)]
        if non_none:
            return _annotation_to_json_schema(non_none[0])
        return {"type": "string"}
    if origin is list:
        item_args = get_args(ann)
        item_schema = _annotation_to_json_schema(item_args[0]) if item_args else {"type": "string"}
        return {"type": "array", "items": item_schema}
    if ann is int:
        return {"type": "integer"}
    if ann is float:
        return {"type": "number"}
    if ann is bool:
        return {"type": "boolean"}
    return {"type": "string"}


def _parse_arg_docs(doc: str) -> dict[str, str]:
    arg_docs: dict[str, str] = {}
    if not doc:
        return arg_docs
    in_args = False
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped.startswith("Args:"):
            in_args = True
            continue
        if in_args:
            if not stripped:
                continue
            m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*):\s*(.+)$", stripped)
            if m:
                arg_docs[m.group(1)] = m.group(2).strip()
    return arg_docs


def _build_openai_tools_for_functions(functions: list[Any]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for fn in functions:
        if fn.__name__ in seen_names:
            continue
        seen_names.add(fn.__name__)
        sig = inspect.signature(fn)
        try:
            hints = get_type_hints(fn)
        except Exception:
            hints = {}
        doc = inspect.getdoc(fn) or ""
        summary = doc.splitlines()[0].strip() if doc else fn.__name__
        arg_docs = _parse_arg_docs(doc)

        properties: dict[str, Any] = {}
        required: list[str] = []
        for param_name, param in sig.parameters.items():
            if param_name == "emit":
                continue
            ann = hints.get(param_name, str)
            prop = _annotation_to_json_schema(ann)
            if param_name in arg_docs:
                prop["description"] = arg_docs[param_name]
            properties[param_name] = prop
            if param.default is inspect.Parameter.empty:
                required.append(param_name)

        tools.append(
            {
                "type": "function",
                "function": {
                    "name": fn.__name__,
                    "description": summary,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                },
            }
        )
    return tools


def get_all_openai_tools() -> list[dict[str, Any]]:
    return _build_openai_tools_for_functions(list(TOOL_DECLARATIONS) + SKILL_MANAGER.get_tool_functions())


OPENAI_TOOL_DECLARATIONS = get_all_openai_tools()


def _format_tool_preview(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "run_powershell":
        return str(args.get("command", ""))
    if tool_name == "run_python_script":
        name = args.get("script_name") or "inline"
        code = str(args.get("code", ""))
        first_line = code.splitlines()[0] if code.splitlines() else ""
        return f"[{name}] {first_line[:120]}"
    if tool_name == "web_search":
        return f"query={args.get('query', '')}"
    if tool_name == "fetch_webpage":
        return str(args.get("url", ""))
    if tool_name == "open_application":
        return f"{args.get('target', '')} {args.get('arguments', '')}".strip()
    if tool_name == "manage_files_folders":
        return f"{args.get('action', '')} -> {args.get('path', '')}"
    if tool_name.startswith("gui_"):
        return f"{tool_name}: {args.get('action', args.get('title_query', 'captura'))}"
    if tool_name.startswith("browser_"):
        return f"{tool_name}: {args.get('url', args.get('action', 'inspect'))}"
    if tool_name == "solicitar_e_instalar_skill":
        return f"skill={args.get('skill_name', '')} pkgs={args.get('pip_packages', [])}"
    if tool_name == "gestionar_credencial_skill":
        return f"{args.get('action', '')} -> {args.get('key_name', args.get('login_url', ''))}"
    return json.dumps(args, ensure_ascii=False)


def _history_has_images(messages: list[dict[str, Any]]) -> bool:
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    return True
    return False


class JarvisSession:
    """Manages one conversation session with Groq Cloud and local tool execution."""

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = (model_name or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        self.vision_model = VISION_MODEL
        self.history: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.history.clear()

    def set_model(self, model_name: str) -> None:
        if model_name.strip():
            self.model_name = model_name.strip()

    def _trim_history(self) -> None:
        if len(self.history) > MAX_HISTORY_ITEMS:
            trimmed = self.history[-MAX_HISTORY_ITEMS:]
            while trimmed and trimmed[0].get("role") != "user":
                trimmed.pop(0)
            self.history = trimmed

        # Strip heavy base64 images from older messages so future text turns run cleanly on llama-3.3-70b-versatile
        for msg in self.history:
            content = msg.get("content")
            if isinstance(content, list):
                has_img = any(isinstance(p, dict) and p.get("type") == "image_url" for p in content)
                if has_img:
                    texts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
                    msg["content"] = (" ".join(texts).strip() + " [Captura visual previa procesada]").strip()

    async def _create_completion(
        self,
        client: Groq,
        messages: list[dict[str, Any]],
        use_vision: bool,
        emit: EventEmitter,
    ) -> tuple[Any, str]:
        if use_vision:
            candidates = [self.vision_model]
        else:
            candidates = list(dict.fromkeys([self.model_name] + [m for m in MODEL_CANDIDATES if m != self.model_name]))

        last_exc: Exception | None = None
        for idx, candidate in enumerate(candidates):
            try:
                active_tools = get_all_openai_tools()
                response = await asyncio.to_thread(
                    client.chat.completions.create,
                    model=candidate,
                    messages=messages,
                    tools=active_tools,
                    tool_choice="auto",
                    temperature=0.35,
                    max_tokens=2048,
                )
                if not use_vision and candidate != self.model_name:
                    self.model_name = candidate
                    await emit(
                        {
                            "type": "console_info",
                            "message": f"Modelo cambiado automáticamente a: {candidate}",
                        }
                    )
                return response, candidate
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                is_auth = "401" in msg or "403" in msg or "invalid_api_key" in msg or "authentication" in msg
                is_recoverable = (not is_auth) and (
                    "429" in msg
                    or "rate_limit" in msg
                    or "rate limit" in msg
                    or "quota" in msg
                    or "404" in msg
                    or "model_not_found" in msg
                    or "503" in msg
                    or "overloaded" in msg
                )
                if is_recoverable and idx < len(candidates) - 1:
                    next_model = candidates[idx + 1]
                    await emit(
                        {
                            "type": "console_info",
                            "message": f"Modelo '{candidate}' no disponible o con límite; probando '{next_model}'...",
                        }
                    )
                    continue
                raise

        if last_exc:
            raise last_exc
        raise RuntimeError("No se pudo obtener respuesta de Groq Cloud.")

    async def handle_user_message(self, user_text: str, emit: EventEmitter) -> str:
        api_key = get_groq_api_key()
        if not api_key:
            msg = (
                "No encontré la clave GROQ_API_KEY. "
                f"Pégala después de GROQ_API_KEY= en el archivo {BASE_DIR / '.env'}."
            )
            await emit({"type": "error", "message": msg})
            return msg

        client = Groq(api_key=api_key)
        self._trim_history()
        self.history.append({"role": "user", "content": user_text})

        active_model_label = self.model_name
        await emit({"type": "state", "state": "thinking", "detail": f"Consultando a {active_model_label}..."})

        for iteration in range(1, MAX_TOOL_ITERATIONS + 1):
            # Use Llama-4 Scout vision model whenever the active turn contains screenshots
            use_vision = _history_has_images(self.history)
            full_messages = [{"role": "system", "content": _build_system_instruction()}] + self.history

            try:
                response, used_model = await self._create_completion(client, full_messages, use_vision, emit)
                active_model_label = used_model
            except Exception as exc:
                err_str = str(exc)
                low = err_str.lower()
                if "401" in low or "invalid_api_key" in low or "authentication" in low:
                    friendly = f"La clave GROQ_API_KEY parece inválida. Revisa tu clave gsk_ en {BASE_DIR / '.env'}."
                elif "429" in low or "rate" in low or "quota" in low:
                    friendly = "Se alcanzó temporalmente el límite de velocidad o cuota de Groq. Intenta de nuevo en unos segundos."
                elif "model_not_found" in low or "404" in low:
                    friendly = f"El modelo '{self.vision_model if use_vision else self.model_name}' no está disponible en tu cuenta de Groq."
                else:
                    friendly = f"Error al comunicarse con Groq Cloud: {err_str}"
                await emit({"type": "error", "message": friendly})
                return friendly

            choice_msg = response.choices[0].message
            tool_calls = getattr(choice_msg, "tool_calls", None) or []

            if not tool_calls:
                final_text = (getattr(choice_msg, "content", None) or "").strip()
                if not final_text:
                    final_text = "Operación completada, señor."
                self.history.append({"role": "assistant", "content": final_text})
                return final_text

            self.history.append(
                {
                    "role": "assistant",
                    "content": getattr(choice_msg, "content", None) or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments or "{}",
                            },
                        }
                        for tc in tool_calls
                    ],
                }
            )

            pending_images: list[tuple[bytes, str]] = []
            for tc in tool_calls:
                tool_name = tc.function.name or ""
                call_id = tc.id or uuid.uuid4().hex[:8]
                try:
                    raw_args = tc.function.arguments or "{}"
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    if not isinstance(args, dict):
                        args = {}
                except Exception as exc:
                    args = {}
                    result: dict[str, Any] = {"ok": False, "error": f"JSON inválido en argumentos de {tool_name}: {exc}"}
                else:
                    await emit(
                        {
                            "type": "state",
                            "state": "thinking",
                            "detail": f"[{active_model_label}] Ejecutando {tool_name} ({iteration}/{MAX_TOOL_ITERATIONS})...",
                        }
                    )
                    await emit(
                        {
                            "type": "tool_start",
                            "id": call_id,
                            "tool": tool_name,
                            "args": args,
                            "preview": _format_tool_preview(tool_name, args),
                        }
                    )

                    live_registry = {**ASYNC_TOOL_REGISTRY, **SKILL_MANAGER.get_async_registry()}
                    impl = live_registry.get(tool_name)
                    if impl is None:
                        result = {"ok": False, "error": f"Herramienta desconocida: {tool_name}"}
                    else:
                        try:
                            result = await impl(**args, emit=emit)
                        except TypeError as exc:
                            result = {"ok": False, "error": f"Argumentos inválidos para {tool_name}: {exc}"}
                        except Exception as exc:
                            result = {"ok": False, "error": f"Fallo al ejecutar {tool_name}: {exc}"}

                img_bytes = result.pop("__image_bytes__", None) if isinstance(result, dict) else None
                img_mime = result.pop("__image_mime__", "image/png") if isinstance(result, dict) else "image/png"
                if isinstance(img_bytes, (bytes, bytearray)) and img_bytes:
                    pending_images.append((bytes(img_bytes), str(img_mime)))

                await emit(
                    {
                        "type": "tool_end",
                        "id": call_id,
                        "tool": tool_name,
                        "ok": bool(result.get("ok", True)),
                        "result": result,
                    }
                )

                self.history.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

            if pending_images:
                await emit(
                    {
                        "type": "console_info",
                        "message": f"Captura visual detectada; analizando con {self.vision_model}...",
                    }
                )
                content_parts: list[dict[str, Any]] = [
                    {
                        "type": "text",
                        "text": (
                            "Aquí tienes la captura visual actual solicitada. "
                            "Analízala con precisión (incluyendo coordenadas x,y de la cuadrícula si aplica) "
                            "para ejecutar la siguiente acción o responder al usuario."
                        ),
                    }
                ]
                for img_bytes, img_mime in pending_images:
                    b64 = base64.b64encode(img_bytes).decode("ascii")
                    content_parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{img_mime};base64,{b64}"},
                        }
                    )
                self.history.append({"role": "user", "content": content_parts})

        return "Completé el máximo de pasos permitidos para esta operación, señor. Revisa la consola de registros para ver el detalle."


def list_available_models() -> list[str]:
    """Return available Groq models or fallback candidate list."""
    api_key = get_groq_api_key()
    if not api_key:
        return list(dict.fromkeys(MODEL_CANDIDATES))
    try:
        client = Groq(api_key=api_key)
        models = [m.id for m in client.models.list().data if getattr(m, "id", None)]
        if models:
            prioritized = [m for m in MODEL_CANDIDATES if m in models]
            rest = [m for m in models if m not in prioritized]
            return prioritized + rest[:20]
    except Exception:
        pass
    return list(dict.fromkeys(MODEL_CANDIDATES))
