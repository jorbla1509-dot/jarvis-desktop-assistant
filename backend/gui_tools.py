from __future__ import annotations

import asyncio
import io
import time
from typing import Any

import pyautogui
import pygetwindow as gw
import pyperclip
from PIL import Image, ImageDraw, ImageFont

from .config import TMP_DIR

# Safety: moving mouse to top-left corner (0, 0) aborts any PyAutoGUI call immediately.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

LAST_SCREEN_PATH = TMP_DIR / "last_screen.png"


def _list_visible_windows() -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    for w in gw.getAllWindows():
        title = (w.title or "").strip()
        if not title:
            continue
        if w.width <= 0 or w.height <= 0:
            continue
        windows.append(
            {
                "title": title,
                "left": int(w.left),
                "top": int(w.top),
                "width": int(w.width),
                "height": int(w.height),
                "minimized": bool(w.isMinimized),
                "maximized": bool(w.isMaximized),
                "active": bool(w.isActive),
            }
        )
    return windows[:40]


def _annotate_coordinate_grid(img: Image.Image, step: int = 200) -> Image.Image:
    annotated = img.copy().convert("RGBA")
    overlay = Image.new("RGBA", annotated.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()
    w, h = annotated.size

    for x in range(step, w, step):
        draw.line([(x, 0), (x, h)], fill=(0, 212, 255, 70), width=1)
        draw.rectangle([x + 2, 2, x + 46, 16], fill=(10, 15, 28, 175))
        draw.text((x + 4, 4), f"x={x}", fill=(0, 240, 255, 235), font=font)

    for y in range(step, h, step):
        draw.line([(0, y), (w, y)], fill=(0, 212, 255, 70), width=1)
        draw.rectangle([2, y + 2, 46, y + 16], fill=(10, 15, 28, 175))
        draw.text((4, y + 4), f"y={y}", fill=(0, 240, 255, 235), font=font)

    combined = Image.alpha_composite(annotated, overlay)
    return combined.convert("RGB")


def _encode_for_vision_model(img: Image.Image, max_width: int = 1600) -> bytes:
    if img.width > max_width:
        ratio = max_width / float(img.width)
        new_size = (max_width, max(1, int(img.height * ratio)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _see_screen_sync(
    annotate_grid: bool = True,
    region_x: int | None = None,
    region_y: int | None = None,
    region_w: int | None = None,
    region_h: int | None = None,
) -> dict[str, Any]:
    pyautogui.FAILSAFE = True
    screen_w, screen_h = pyautogui.size()
    cursor_x, cursor_y = pyautogui.position()

    try:
        if None not in (region_x, region_y, region_w, region_h) and int(region_w or 0) > 0 and int(region_h or 0) > 0:
            region = (int(region_x), int(region_y), int(region_w), int(region_h))
            shot = pyautogui.screenshot(region=region)
        else:
            region = None
            shot = pyautogui.screenshot()
    except Exception as exc:
        return {
            "ok": False,
            "screen_width": int(screen_w),
            "screen_height": int(screen_h),
            "cursor": {"x": int(cursor_x), "y": int(cursor_y)},
            "visible_windows": _list_visible_windows(),
            "error": f"No se pudo capturar la pantalla (posiblemente escritorio bloqueado o sesión sin pantalla activa): {exc}",
        }

    shot.save(LAST_SCREEN_PATH)
    vis_img = _annotate_coordinate_grid(shot) if (annotate_grid and region is None) else shot
    png_bytes = _encode_for_vision_model(vis_img)

    active_win = gw.getActiveWindow()
    active_title = active_win.title.strip() if active_win and active_win.title else ""

    return {
        "ok": True,
        "screen_width": int(screen_w),
        "screen_height": int(screen_h),
        "cursor": {"x": int(cursor_x), "y": int(cursor_y)},
        "active_window": active_title,
        "visible_windows": _list_visible_windows(),
        "saved_path": str(LAST_SCREEN_PATH),
        "grid_annotated": bool(annotate_grid and region is None),
        "region": region,
        "note": "Las coordenadas x,y de la cuadricula corresponden a los pixeles reales de pantalla (screen_width x screen_height).",
        "__image_bytes__": png_bytes,
        "__image_mime__": "image/png",
    }


async def exec_gui_see_screen(
    annotate_grid: bool = True,
    region_x: int | None = None,
    region_y: int | None = None,
    region_w: int | None = None,
    region_h: int | None = None,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "gui_see_screen",
                "stream": "stdout",
                "line": "Capturando pantalla actual de Windows...",
            }
        )
    return await asyncio.to_thread(
        _see_screen_sync,
        annotate_grid,
        region_x,
        region_y,
        region_w,
        region_h,
    )


def _mouse_action_sync(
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
    pyautogui.FAILSAFE = True
    act = action.strip().lower()
    dur = max(0.0, min(float(duration), 2.0))

    try:
        if act == "move":
            if x is None or y is None:
                return {"ok": False, "error": "Se requieren x e y para mover el raton."}
            pyautogui.moveTo(int(x), int(y), duration=dur)
        elif act == "click":
            if x is not None and y is not None:
                pyautogui.click(int(x), int(y), clicks=max(1, int(clicks)), button=button, duration=dur)
            else:
                pyautogui.click(clicks=max(1, int(clicks)), button=button)
        elif act == "double_click":
            if x is not None and y is not None:
                pyautogui.doubleClick(int(x), int(y), button=button, duration=dur)
            else:
                pyautogui.doubleClick(button=button)
        elif act == "right_click":
            if x is not None and y is not None:
                pyautogui.rightClick(int(x), int(y), duration=dur)
            else:
                pyautogui.rightClick()
        elif act == "drag":
            if drag_to_x is None or drag_to_y is None:
                return {"ok": False, "error": "Se requieren drag_to_x y drag_to_y para arrastrar."}
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y), duration=min(dur, 0.25))
            pyautogui.dragTo(int(drag_to_x), int(drag_to_y), duration=max(0.15, dur), button=button)
        elif act == "scroll":
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y), duration=0.1)
            pyautogui.scroll(int(scroll_amount))
        else:
            return {"ok": False, "error": f"Accion de raton no soportada: {action}"}

        pos = pyautogui.position()
        return {"ok": True, "action": act, "cursor": {"x": int(pos.x), "y": int(pos.y)}}
    except pyautogui.FailSafeException:
        return {
            "ok": False,
            "failsafe_triggered": True,
            "error": "Failsafe de seguridad activado: el raton se movio a la esquina superior izquierda (0,0).",
        }
    except Exception as exc:
        return {"ok": False, "action": act, "error": str(exc)}


async def exec_gui_mouse_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    drag_to_x: int | None = None,
    drag_to_y: int | None = None,
    scroll_amount: int = 0,
    duration: float = 0.2,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "gui_mouse_action",
                "stream": "stdout",
                "line": f"Raton [{action}] x={x} y={y}",
            }
        )
    return await asyncio.to_thread(
        _mouse_action_sync,
        action,
        x,
        y,
        button,
        clicks,
        drag_to_x,
        drag_to_y,
        scroll_amount,
        duration,
    )


def _keyboard_action_sync(
    action: str,
    text: str = "",
    key: str = "",
    keys: list[str] | None = None,
    press_enter: bool = False,
) -> dict[str, Any]:
    pyautogui.FAILSAFE = True
    act = action.strip().lower()

    try:
        if act == "type_text":
            if not text:
                return {"ok": False, "error": "El texto a escribir esta vacio."}
            # Use clipboard paste when text contains non-ASCII characters (accents, ñ, emojis)
            is_ascii = all(ord(ch) < 128 for ch in text)
            if is_ascii and len(text) <= 80:
                pyautogui.write(text, interval=0.015)
            else:
                try:
                    prev_clip = pyperclip.paste()
                except Exception:
                    prev_clip = None
                pyperclip.copy(text)
                time.sleep(0.05)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.08)
                if prev_clip is not None:
                    try:
                        pyperclip.copy(prev_clip)
                    except Exception:
                        pass
            if press_enter:
                pyautogui.press("enter")
            return {"ok": True, "action": act, "length": len(text), "press_enter": press_enter}

        if act == "press_key":
            target_key = (key or (keys[0] if keys else "")).strip()
            if not target_key:
                return {"ok": False, "error": "Se requiere 'key' para press_key."}
            pyautogui.press(target_key)
            return {"ok": True, "action": act, "key": target_key}

        if act == "hotkey":
            combo = [k.strip().lower() for k in (keys or []) if k and k.strip()]
            if not combo and key:
                combo = [part.strip().lower() for part in key.replace("+", " ").split() if part.strip()]
            if not combo:
                return {"ok": False, "error": "Se requiere 'keys' (ej. ['ctrl', 'c']) para hotkey."}
            pyautogui.hotkey(*combo)
            return {"ok": True, "action": act, "keys": combo}

        return {"ok": False, "error": f"Accion de teclado no soportada: {action}"}
    except pyautogui.FailSafeException:
        return {
            "ok": False,
            "failsafe_triggered": True,
            "error": "Failsafe de seguridad activado: el raton se movio a la esquina superior izquierda (0,0).",
        }
    except Exception as exc:
        return {"ok": False, "action": act, "error": str(exc)}


async def exec_gui_keyboard_action(
    action: str,
    text: str = "",
    key: str = "",
    keys: list[str] | None = None,
    press_enter: bool = False,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "gui_keyboard_action",
                "stream": "stdout",
                "line": f"Teclado [{action}] {key or keys or text[:40]}",
            }
        )
    return await asyncio.to_thread(_keyboard_action_sync, action, text, key, keys, press_enter)


def _window_action_sync(action: str, title_query: str = "") -> dict[str, Any]:
    act = action.strip().lower()
    if act == "list":
        return {"ok": True, "windows": _list_visible_windows()}

    query = title_query.strip().lower()
    if not query:
        return {"ok": False, "error": "Se requiere 'title_query' para buscar la ventana."}

    matches = [w for w in gw.getAllWindows() if (w.title or "").strip() and query in w.title.lower()]
    if not matches:
        return {"ok": False, "error": f"No se encontro ninguna ventana que coincida con '{title_query}'."}

    win = matches[0]
    try:
        if act in {"focus", "activate"}:
            if win.isMinimized:
                win.restore()
            try:
                win.activate()
            except Exception:
                # Windows pygetwindow quirk: Send Alt key then activate
                pyautogui.press("alt")
                win.activate()
        elif act == "minimize":
            win.minimize()
        elif act == "maximize":
            if win.isMinimized:
                win.restore()
            win.maximize()
        elif act == "restore":
            win.restore()
        elif act == "close":
            win.close()
        else:
            return {"ok": False, "error": f"Accion de ventana no soportada: {action}"}

        return {
            "ok": True,
            "action": act,
            "window": {
                "title": win.title,
                "left": int(win.left),
                "top": int(win.top),
                "width": int(win.width),
                "height": int(win.height),
            },
        }
    except Exception as exc:
        return {"ok": False, "action": act, "title": win.title, "error": str(exc)}


async def exec_gui_window_action(
    action: str,
    title_query: str = "",
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "gui_window_action",
                "stream": "stdout",
                "line": f"Ventana [{action}] {title_query}",
            }
        )
    return await asyncio.to_thread(_window_action_sync, action, title_query)
