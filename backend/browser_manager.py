from __future__ import annotations

import asyncio
import concurrent.futures
import os
import queue
import threading
from typing import Any, Callable

from .config import BROWSER_PROFILE_DIR, PLAYWRIGHT_BROWSERS_DIR, TMP_DIR

os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(PLAYWRIGHT_BROWSERS_DIR)


class PersistentBrowserManager:
    """Runs Playwright sync API on a single dedicated worker thread with persistent profile on E:."""

    def __init__(self) -> None:
        self._tasks: queue.Queue[tuple[Callable[[], Any], concurrent.futures.Future[Any]] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pw: Any = None
        self._context: Any = None
        self._cdp_browser: Any = None
        self._active_page: Any = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._worker_loop, name="JarvisPlaywrightWorker", daemon=True)
            self._thread.start()

    def _worker_loop(self) -> None:
        while True:
            item = self._tasks.get()
            if item is None:
                self._shutdown_sync()
                break
            fn, fut = item
            if fut.set_running_or_notify_cancel():
                try:
                    res = fn()
                    fut.set_result(res)
                except Exception as exc:
                    fut.set_exception(exc)

    def _submit(self, fn: Callable[[], Any], timeout: float = 45.0) -> Any:
        self._ensure_worker()
        fut: concurrent.futures.Future[Any] = concurrent.futures.Future()
        self._tasks.put((fn, fut))
        return fut.result(timeout=timeout)

    def _ensure_browser_sync(self, use_cdp_url: str = "") -> Any:
        from playwright.sync_api import sync_playwright

        if self._pw is None:
            self._pw = sync_playwright().start()

        # Check if existing context/pages are still open
        if self._context is not None:
            try:
                pages = self._context.pages
                if self._active_page is None or self._active_page.is_closed():
                    self._active_page = pages[0] if pages else self._context.new_page()
                return self._active_page
            except Exception:
                self._context = None
                self._active_page = None

        if use_cdp_url.strip():
            self._cdp_browser = self._pw.chromium.connect_over_cdp(use_cdp_url.strip())
            contexts = self._cdp_browser.contexts
            self._context = contexts[0] if contexts else self._cdp_browser.new_context()
            pages = self._context.pages
            self._active_page = pages[0] if pages else self._context.new_page()
            return self._active_page

        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self._context = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_PROFILE_DIR),
            headless=False,
            viewport=None,
            accept_downloads=True,
            downloads_path=str(TMP_DIR),
            args=[
                "--start-maximized",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        pages = self._context.pages
        self._active_page = pages[0] if pages else self._context.new_page()
        return self._active_page

    def _get_page_snapshot(self, page: Any, include_screenshot: bool = False) -> dict[str, Any]:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass

        title = ""
        try:
            title = page.title()
        except Exception:
            pass

        url = page.url

        dom_info: dict[str, Any] = {"text_excerpt": "", "elements": []}
        try:
            dom_info = page.evaluate(
                """() => {
                    const text = (document.body && document.body.innerText) ? document.body.innerText : '';
                    const cleanText = text.replace(/\\s+/g, ' ').trim().slice(0, 3500);
                    const nodes = Array.from(document.querySelectorAll('a, button, input, textarea, select, [role="button"], [role="textbox"]'));
                    const elements = [];
                    for (const el of nodes) {
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 2 || rect.height < 2) continue;
                        if (rect.bottom < 0 || rect.top > window.innerHeight * 2) continue;
                        const tag = el.tagName.toLowerCase();
                        const id = el.id ? '#' + el.id : '';
                        const aria = el.getAttribute('aria-label') || '';
                        const placeholder = el.getAttribute('placeholder') || '';
                        const name = el.getAttribute('name') || '';
                        const type = el.getAttribute('type') || '';
                        const txt = (el.innerText || el.value || aria || placeholder || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
                        let selector = tag + id;
                        if (!id) {
                            if (aria) selector = `${tag}[aria-label="${aria.replace(/"/g, '\\"')}"]`;
                            else if (name) selector = `${tag}[name="${name.replace(/"/g, '\\"')}"]`;
                            else if (placeholder) selector = `${tag}[placeholder="${placeholder.replace(/"/g, '\\"')}"]`;
                        }
                        elements.push({
                            tag,
                            type,
                            text: txt,
                            aria,
                            selector,
                            href: el.getAttribute('href') || ''
                        });
                        if (elements.length >= 40) break;
                    }
                    return { text_excerpt: cleanText, elements };
                }"""
            )
        except Exception:
            pass

        result: dict[str, Any] = {
            "ok": True,
            "url": url,
            "title": title,
            "profile_dir": str(BROWSER_PROFILE_DIR),
            "text_excerpt": dom_info.get("text_excerpt", ""),
            "interactive_elements": dom_info.get("elements", []),
        }

        if include_screenshot:
            try:
                shot_path = TMP_DIR / "last_browser.png"
                png_bytes = page.screenshot(type="png")
                shot_path.write_bytes(png_bytes)
                result["screenshot_path"] = str(shot_path)
                result["__image_bytes__"] = png_bytes
                result["__image_mime__"] = "image/png"
            except Exception:
                pass

        return result

    def open_url(self, url: str, use_cdp_url: str = "", include_screenshot: bool = True) -> dict[str, Any]:
        target = url.strip()
        if not target.startswith(("http://", "https://", "about:", "file://")):
            target = "https://" + target

        def _job() -> dict[str, Any]:
            page = self._ensure_browser_sync(use_cdp_url=use_cdp_url)
            page.goto(target, wait_until="domcontentloaded", timeout=30000)
            try:
                page.bring_to_front()
            except Exception:
                pass
            return self._get_page_snapshot(page, include_screenshot=include_screenshot)

        return self._submit(_job, timeout=45.0)

    def inspect_page(self, include_screenshot: bool = True) -> dict[str, Any]:
        def _job() -> dict[str, Any]:
            page = self._ensure_browser_sync()
            return self._get_page_snapshot(page, include_screenshot=include_screenshot)

        return self._submit(_job, timeout=30.0)

    def interact(
        self,
        action: str,
        selector: str = "",
        text: str = "",
        key: str = "",
        timeout_ms: int = 10000,
        include_screenshot: bool = True,
    ) -> dict[str, Any]:
        act = action.strip().lower()
        t_ms = max(1000, min(int(timeout_ms), 30000))

        def _job() -> dict[str, Any]:
            page = self._ensure_browser_sync()
            try:
                page.bring_to_front()
            except Exception:
                pass

            if act == "click":
                if selector:
                    page.locator(selector).first.click(timeout=t_ms)
                elif text:
                    page.get_by_text(text, exact=False).first.click(timeout=t_ms)
                else:
                    return {"ok": False, "error": "Se requiere 'selector' o 'text' para click."}
            elif act == "fill":
                if not selector:
                    return {"ok": False, "error": "Se requiere 'selector' para fill."}
                page.locator(selector).first.fill(text, timeout=t_ms)
            elif act == "type":
                if selector:
                    page.locator(selector).first.click(timeout=t_ms)
                page.keyboard.type(text, delay=25)
            elif act == "press":
                k = key or text or "Enter"
                if selector:
                    page.locator(selector).first.press(k, timeout=t_ms)
                else:
                    page.keyboard.press(k)
            elif act == "scroll":
                delta = 650 if text.lower() != "up" else -650
                page.mouse.wheel(0, delta)
            elif act == "back":
                page.go_back(wait_until="domcontentloaded", timeout=t_ms)
            elif act == "reload":
                page.reload(wait_until="domcontentloaded", timeout=t_ms)
            elif act == "wait":
                page.wait_for_timeout(min(max(500, int(text or 1500)), 10000))
            else:
                return {"ok": False, "error": f"Accion de navegador no soportada: {action}"}

            page.wait_for_timeout(450)
            return self._get_page_snapshot(page, include_screenshot=include_screenshot)

        return self._submit(_job, timeout=45.0)

    def manage_tabs(self, action: str, index: int = 0, url: str = "") -> dict[str, Any]:
        act = action.strip().lower()

        def _job() -> dict[str, Any]:
            page = self._ensure_browser_sync()
            assert self._context is not None
            pages = self._context.pages

            if act == "list":
                tabs = []
                for idx, p in enumerate(pages):
                    try:
                        t = p.title()
                    except Exception:
                        t = ""
                    tabs.append({"index": idx, "url": p.url, "title": t, "active": p == self._active_page})
                return {"ok": True, "tabs": tabs}

            if act == "new":
                new_p = self._context.new_page()
                self._active_page = new_p
                if url.strip():
                    target = url.strip() if url.strip().startswith(("http://", "https://")) else "https://" + url.strip()
                    new_p.goto(target, wait_until="domcontentloaded", timeout=30000)
                new_p.bring_to_front()
                return self._get_page_snapshot(new_p, include_screenshot=True)

            if act == "switch":
                if index < 0 or index >= len(pages):
                    return {"ok": False, "error": f"Indice de pestana fuera de rango: {index}"}
                self._active_page = pages[index]
                self._active_page.bring_to_front()
                return self._get_page_snapshot(self._active_page, include_screenshot=True)

            if act == "close":
                target_p = pages[index] if 0 <= index < len(pages) else page
                target_p.close()
                remaining = self._context.pages
                self._active_page = remaining[0] if remaining else None
                return {"ok": True, "remaining_tabs": len(remaining)}

            return {"ok": False, "error": f"Accion de pestana no soportada: {action}"}

        return self._submit(_job, timeout=45.0)

    def _shutdown_sync(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        try:
            if self._cdp_browser is not None:
                self._cdp_browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._context = None
        self._cdp_browser = None
        self._active_page = None
        self._pw = None

    def shutdown(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._tasks.put(None)
            self._thread.join(timeout=4.0)


BROWSER_MANAGER = PersistentBrowserManager()


async def exec_browser_open(
    url: str,
    use_cdp_url: str = "",
    include_screenshot: bool = True,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "browser_open",
                "stream": "stdout",
                "line": f"Abriendo en el navegador persistente local: {url}",
            }
        )
    try:
        return await asyncio.to_thread(BROWSER_MANAGER.open_url, url, use_cdp_url, include_screenshot)
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}


async def exec_browser_inspect(
    include_screenshot: bool = True,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "browser_inspect",
                "stream": "stdout",
                "line": "Inspeccionando pagina activa en Playwright...",
            }
        )
    try:
        return await asyncio.to_thread(BROWSER_MANAGER.inspect_page, include_screenshot)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def exec_browser_interact(
    action: str,
    selector: str = "",
    text: str = "",
    key: str = "",
    timeout_ms: int = 10000,
    include_screenshot: bool = True,
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "browser_interact",
                "stream": "stdout",
                "line": f"Navegador [{action}] selector={selector or '-'} text={text[:40] or '-'}",
            }
        )
    try:
        return await asyncio.to_thread(
            BROWSER_MANAGER.interact,
            action,
            selector,
            text,
            key,
            timeout_ms,
            include_screenshot,
        )
    except Exception as exc:
        return {"ok": False, "action": action, "error": str(exc)}


async def exec_browser_tabs(
    action: str,
    index: int = 0,
    url: str = "",
    emit: Any = None,
) -> dict[str, Any]:
    if emit:
        await emit(
            {
                "type": "tool_output",
                "tool": "browser_tabs",
                "stream": "stdout",
                "line": f"Pestanas [{action}] index={index} url={url}",
            }
        )
    try:
        return await asyncio.to_thread(BROWSER_MANAGER.manage_tabs, action, index, url)
    except Exception as exc:
        return {"ok": False, "action": action, "error": str(exc)}
