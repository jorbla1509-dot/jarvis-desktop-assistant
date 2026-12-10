from __future__ import annotations

import asyncio
import ctypes
import datetime as dt
import math
import os
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

# Force all temporary/cache/browser directories to E: before importing multimedia libs
BASE_DIR = Path(__file__).resolve().parent
TMP_DIR = BASE_DIR / "tmp"
TMP_DIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMP_DIR)
os.environ["TMP"] = str(TMP_DIR)
os.environ["TMPDIR"] = str(TMP_DIR)
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BASE_DIR.parent / "playwright_browsers"))
os.environ.setdefault("PIP_CACHE_DIR", str(BASE_DIR.parent / "pip_cache"))

from PyQt6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QConicalGradient, QCursor, QFont, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QInputDialog,
    QMessageBox,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from backend.browser_manager import BROWSER_MANAGER
from backend.hitl_bridge import HITL_BRIDGE
from backend.config import DEFAULT_MODEL, HOST, LOGS_DIR, PORT, get_groq_api_key
from backend.server import app as web_app
from backend.groq_agent import JarvisSession
from backend.voice_engine import VoiceListener, VoiceSpeaker

LOG_FILE = LOGS_DIR / "jarvis.log"


def _acquire_single_instance_mutex() -> Any:
    """Prevent duplicate JARVIS instances on Windows."""
    try:
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\JARVIS_DESKTOP_ORB_MUTEX")
        last_err = ctypes.windll.kernel32.GetLastError()
        if last_err == 183:  # ERROR_ALREADY_EXISTS
            return None
        return mutex
    except Exception:
        return True


def _append_file_log(category: str, message: str) -> None:
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] [{category.upper()}] {message}\n")
    except Exception:
        pass


class JarvisSignals(QObject):
    state_changed = pyqtSignal(str, str)
    speech_level = pyqtSignal(float)
    log_entry = pyqtSignal(str, str)
    model_changed = pyqtSignal(str)
    hitl_requested = pyqtSignal(object)
    hitl_voice_decision = pyqtSignal(object, bool)
    hitl_timed_out = pyqtSignal(object)


class JarvisOrbWidget(QWidget):
    """Frameless, always-on-top translucent floating blue orb (~60x60 visual core)."""

    CANVAS_SIZE = 84

    def __init__(
        self,
        on_toggle_mic: Any,
        on_show_console: Any,
        on_manual_wake: Any,
        on_quit: Any,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.CANVAS_SIZE, self.CANVAS_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._on_toggle_mic = on_toggle_mic
        self._on_show_console = on_show_console
        self._on_manual_wake = on_manual_wake
        self._on_quit = on_quit

        self._state = "standby"
        self._detail = "En espera ('Jarvis')"
        self._mic_paused = False
        self._speech_level = 0.0
        self._phase = 0.0

        self._dragging = False
        self._drag_origin_global = QPoint()
        self._window_origin = QPoint()
        self._moved_distance = 0

        self._place_default_corner()
        self.setToolTip("JARVIS — En espera ('Jarvis')")

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick_animation)
        self._anim_timer.start(16)  # ~60 FPS

    def _place_default_corner(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        x = avail.right() - self.CANVAS_SIZE - 22
        y = avail.bottom() - self.CANVAS_SIZE - 22
        self.move(x, y)

    def set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        if detail:
            self._detail = detail
        self.setToolTip(f"JARVIS — {self._detail}")
        self.update()

    def set_mic_paused(self, paused: bool) -> None:
        self._mic_paused = paused
        self.update()

    def set_speech_level(self, level: float) -> None:
        self._speech_level = max(0.0, min(1.0, float(level)))

    def _tick_animation(self) -> None:
        if self._state == "thinking":
            self._phase += 0.16
        elif self._state == "sleep":
            pulse = 0.5 + 0.5 * math.sin(t * 0.45)
            outer_r = 24.0 + pulse * 1.0
            core_r = 13.5
            glow_col = QColor(15, 55, 130, 42)
            mid_col = QColor(15, 55, 125, 85)
            core_col = QColor(55, 110, 185, 110)
        elif self._state == "listening":
            self._phase += 0.11
        elif self._state == "speaking":
            self._phase += 0.14
        else:
            self._phase += 0.045
        self.update()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.CANVAS_SIZE / 2.0
        cy = self.CANVAS_SIZE / 2.0
        t = self._phase

        if self._state == "paused":
            pulse = 0.5 + 0.5 * math.sin(t * 0.7)
            outer_r = 28.0 + pulse * 1.5
            core_r = 16.0
            glow_col = QColor(70, 120, 180, 95)
            mid_col = QColor(45, 95, 160, 180)
            core_col = QColor(120, 175, 225, 210)
        elif self._state == "sleep":
            pulse = 0.5 + 0.5 * math.sin(t * 0.45)
            outer_r = 24.0 + pulse * 1.0
            core_r = 13.5
            glow_col = QColor(15, 55, 130, 42)
            mid_col = QColor(15, 55, 125, 85)
            core_col = QColor(55, 110, 185, 110)
        elif self._state == "listening":
            pulse = 0.5 + 0.5 * math.sin(t * 2.2)
            outer_r = 35.0 + pulse * 5.0
            core_r = 20.0 + pulse * 2.5
            glow_col = QColor(0, 245, 255, 200)
            mid_col = QColor(0, 205, 255, 245)
            core_col = QColor(210, 252, 255, 255)
        elif self._state == "thinking":
            pulse = 0.5 + 0.5 * math.sin(t * 3.2)
            outer_r = 34.0 + pulse * 4.0
            core_r = 17.5 + pulse * 2.5
            glow_col = QColor(40, 145, 255, 185)
            mid_col = QColor(15, 130, 255, 240)
            core_col = QColor(175, 230, 255, 255)
        elif self._state == "speaking":
            lvl = max(0.15, self._speech_level)
            outer_r = 32.0 + lvl * 9.0
            core_r = 18.0 + lvl * 5.5
            glow_col = QColor(0, 215, 255, int(140 + lvl * 95))
            mid_col = QColor(20, 175, 255, 240)
            core_col = QColor(195, 248, 255, 255)
        else:  # standby
            pulse = 0.5 + 0.5 * math.sin(t)
            outer_r = 29.0 + pulse * 3.5
            core_r = 16.5 + pulse * 1.5
            glow_col = QColor(20, 110, 255, int(90 + pulse * 65))
            mid_col = QColor(15, 125, 245, int(165 + pulse * 55))
            core_col = QColor(125, 215, 255, int(205 + pulse * 40))

        # Outer radial halo
        halo_grad = QRadialGradient(cx, cy, outer_r)
        halo_grad.setColorAt(0.0, glow_col)
        halo_grad.setColorAt(0.55, QColor(glow_col.red(), glow_col.green(), glow_col.blue(), int(glow_col.alpha() * 0.45)))
        halo_grad.setColorAt(1.0, QColor(0, 120, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo_grad)
        painter.drawEllipse(QRectF(cx - outer_r, cy - outer_r, outer_r * 2, outer_r * 2))

        # State-specific dynamic rings / waves
        if self._state == "listening":
            ring_r = 23.0 + ((t * 4.5) % 14.0)
            ring_alpha = max(0, int(190 * (1.0 - (ring_r - 23.0) / 14.0)))
            pen = QPen(QColor(0, 255, 255, ring_alpha), 2.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2))

        elif self._state == "thinking":
            arc_r = 25.5
            angle_deg = (t * 120.0) % 360.0
            conical = QConicalGradient(cx, cy, -angle_deg)
            conical.setColorAt(0.0, QColor(0, 245, 255, 255))
            conical.setColorAt(0.35, QColor(30, 130, 255, 180))
            conical.setColorAt(0.65, QColor(0, 120, 255, 0))
            conical.setColorAt(1.0, QColor(0, 245, 255, 255))
            painter.setPen(QPen(conical, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(cx - arc_r, cy - arc_r, arc_r * 2, arc_r * 2))

        elif self._state == "speaking":
            lvl = max(0.15, self._speech_level)
            for idx in range(2):
                wave_r = 22.0 + idx * 5.0 + lvl * (7.0 + idx * 2.5)
                alpha = max(25, int((180 - idx * 55) * lvl))
                painter.setPen(QPen(QColor(80, 235, 255, alpha), 1.8))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(cx - wave_r, cy - wave_r, wave_r * 2, wave_r * 2))

        # Luminous core sphere
        core_grad = QRadialGradient(cx - core_r * 0.25, cy - core_r * 0.25, core_r * 1.15)
        core_grad.setColorAt(0.0, core_col)
        core_grad.setColorAt(0.65, mid_col)
        core_grad.setColorAt(1.0, QColor(10, 65, 175, 220))
        painter.setPen(QPen(QColor(150, 235, 255, 150), 1.0))
        painter.setBrush(core_grad)
        painter.drawEllipse(QRectF(cx - core_r, cy - core_r, core_r * 2, core_r * 2))

        # Subtle pause bars when microphone is muted
        if self._state == "paused":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(225, 240, 255, 220))
            painter.drawRoundedRect(QRectF(cx - 5.0, cy - 6.0, 3.2, 12.0), 1.2, 1.2)
            painter.drawRoundedRect(QRectF(cx + 1.8, cy - 6.0, 3.2, 12.0), 1.2, 1.2)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_origin_global = event.globalPosition().toPoint()
            self._window_origin = self.pos()
            self._moved_distance = 0
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: Any) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_origin_global
            self._moved_distance = max(self._moved_distance, delta.manhattanLength())
            self.move(self._window_origin + delta)
            event.accept()

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._moved_distance < 6:
                self._on_manual_wake()
            event.accept()

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: rgba(11, 18, 32, 245);
                color: #E2F1FF;
                border: 1px solid rgba(0, 212, 255, 0.45);
                border-radius: 8px;
                padding: 6px;
                font-family: 'Segoe UI';
                font-size: 12px;
            }
            QMenu::item {
                padding: 7px 18px;
                border-radius: 5px;
            }
            QMenu::item:selected {
                background-color: rgba(0, 180, 255, 0.28);
                color: #FFFFFF;
            }
            QMenu::separator {
                height: 1px;
                background: rgba(0, 212, 255, 0.2);
                margin: 4px 8px;
            }
            """
        )

        mic_label = "Reanudar micrófono" if self._mic_paused else "Pausar micrófono"
        act_mic = QAction(mic_label, menu)
        act_mic.triggered.connect(self._on_toggle_mic)

        act_console = QAction("Ver consola de registros", menu)
        act_console.triggered.connect(self._on_show_console)

        act_quit = QAction("Cerrar JARVIS", menu)
        act_quit.triggered.connect(self._on_quit)

        menu.addAction(act_mic)
        menu.addAction(act_console)
        menu.addSeparator()
        menu.addAction(act_quit)
        menu.exec(global_pos)


class JarvisConsoleWindow(QMainWindow):
    """Discreet log viewer and optional text command console."""

    def __init__(self, on_send_text: Any, on_toggle_mic: Any) -> None:
        super().__init__()
        self._on_send_text = on_send_text
        self._on_toggle_mic = on_toggle_mic

        self.setWindowTitle("JARVIS — Consola de Registros")
        self.resize(760, 500)
        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #09101D;
                color: #E4F2FF;
                font-family: 'Segoe UI';
            }
            QLabel { color: #CBE6FF; }
            QTextEdit {
                background-color: #050A14;
                color: #DCEEFF;
                border: 1px solid #153252;
                border-radius: 8px;
                padding: 10px;
                font-family: 'Cascadia Code', 'Consolas', monospace;
                font-size: 12px;
            }
            QLineEdit {
                background-color: #0D182B;
                color: #FFFFFF;
                border: 1px solid #1E4976;
                border-radius: 7px;
                padding: 8px 12px;
                font-size: 13px;
            }
            QLineEdit:focus { border-color: #00D4FF; }
            QPushButton {
                background-color: #0E3358;
                color: #E6F7FF;
                border: 1px solid #1C689E;
                border-radius: 7px;
                padding: 7px 14px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #154B7D; border-color: #00D4FF; }
            """
        )

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        top_bar = QHBoxLayout()
        self._status_lbl = QLabel("Estado: En espera ('Jarvis')")
        self._status_lbl.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self._model_lbl = QLabel(f"Modelo: {DEFAULT_MODEL}")
        self._model_lbl.setStyleSheet("color: #5ED3FF;")

        self._mic_btn = QPushButton("Pausar micrófono")
        self._mic_btn.clicked.connect(self._on_toggle_mic)

        clear_btn = QPushButton("Limpiar")
        clear_btn.clicked.connect(self._clear_logs)

        top_bar.addWidget(self._status_lbl)
        top_bar.addStretch()
        top_bar.addWidget(self._model_lbl)
        top_bar.addWidget(self._mic_btn)
        top_bar.addWidget(clear_btn)
        layout.addLayout(top_bar)

        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        layout.addWidget(self._log_view, stretch=1)

        input_row = QHBoxLayout()
        self._input = QLineEdit()
        self._input.setPlaceholderText("Escribe una orden manual para JARVIS y presiona Enter...")
        self._input.returnPressed.connect(self._submit_text)
        send_btn = QPushButton("Enviar")
        send_btn.clicked.connect(self._submit_text)
        input_row.addWidget(self._input, stretch=1)
        input_row.addWidget(send_btn)
        layout.addLayout(input_row)

        self.setCentralWidget(central)

    def _clear_logs(self) -> None:
        self._log_view.clear()

    def _submit_text(self) -> None:
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self._on_send_text(text)

    def update_state(self, state: str, detail: str) -> None:
        self._status_lbl.setText(f"Estado: {detail or state}")

    def update_model(self, model_name: str) -> None:
        self._model_lbl.setText(f"Modelo: {model_name}")

    def set_mic_paused(self, paused: bool) -> None:
        self._mic_btn.setText("Reanudar micrófono" if paused else "Pausar micrófono")

    def append_log(self, category: str, message: str) -> None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        colors = {
            "wake": "#00F0FF",
            "user": "#64D2FF",
            "assistant": "#A5F3FC",
            "tool": "#93C5FD",
            "error": "#FF6B81",
            "info": "#94A3B8",
        }
        color = colors.get(category, "#CBD5E1")
        safe_msg = (
            message.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        html = f'<span style="color:#475569;">[{ts}]</span> <span style="color:{color};">[{category.upper()}]</span> {safe_msg}'
        self._log_view.append(html)

    def closeEvent(self, event: Any) -> None:
        # Hide instead of closing the application so the floating orb remains active
        event.ignore()
        self.hide()


class JarvisDesktopApp:
    """Coordinates the desktop orb, local wake-word listener, TTS, approvals, and web console."""

    def __init__(self) -> None:
        self.app = QApplication(sys.argv)
        self.app.setQuitOnLastWindowClosed(False)

        self.signals = JarvisSignals()
        self.session = JarvisSession()
        self._async_loop = asyncio.new_event_loop()
        self._async_thread = threading.Thread(target=self._run_async_loop, name="JarvisAgentLoop", daemon=True)
        self._async_thread.start()
        self._web_server: Any = None
        self._web_thread: threading.Thread | None = None
        self._turn_lock = threading.Lock()
        self._current_turn_id = 0
        self._active_future: Any = None

        self.speaker = VoiceSpeaker(on_level=lambda lvl: self.signals.speech_level.emit(lvl))
        self.listener = VoiceListener(
            on_wake=self._handle_wake,
            on_command=self._handle_command,
            on_barge_in=self._handle_barge_in,
            on_sleep=self._handle_sleep,
            on_state=lambda s, d: self.signals.state_changed.emit(s, d),
            on_log=self._emit_log,
        )

        self.orb = JarvisOrbWidget(
            on_toggle_mic=self.toggle_microphone,
            on_show_console=self.show_console,
            on_manual_wake=self.listener.trigger_manual_listen,
            on_quit=self.shutdown,
        )
        self.console = JarvisConsoleWindow(
            on_send_text=self._handle_command,
            on_toggle_mic=self.toggle_microphone,
        )

        self.signals.state_changed.connect(self._on_state_ui)
        self.signals.speech_level.connect(self.orb.set_speech_level)
        self.signals.log_entry.connect(self.console.append_log)
        self.signals.model_changed.connect(self.console.update_model)
        self.signals.hitl_requested.connect(self._show_hitl_request)
        self.signals.hitl_voice_decision.connect(self._resolve_hitl_voice)
        self.signals.hitl_timed_out.connect(self._expire_hitl_request)
        HITL_BRIDGE.register_handlers(self._request_skill_approval, self._request_credential, self._request_action_approval)

        self._setup_tray()

    def _request_hitl(self, request: dict[str, Any]) -> Any:
        request["event"] = threading.Event()
        request["result"] = None
        request["dialog"] = None
        self.signals.hitl_requested.emit(request)
        if not request["event"].wait(timeout=180):
            self.signals.hitl_timed_out.emit(request)
            return None
        return request["result"]

    def _request_skill_approval(
        self, name: str, description: str, packages: list[str], keys: list[str]
    ) -> bool:
        request = {"kind": "skill", "name": name, "description": description,
                   "packages": packages, "keys": keys}
        return self._request_hitl(request) is True

    def _request_action_approval(self, action: str, details: str) -> bool:
        request = {"kind": "action", "action": action, "details": details}
        return self._request_hitl(request) is True

    def _request_credential(self, key_name: str, description: str) -> str | None:
        request = {"kind": "credential", "key_name": key_name, "description": description}
        result = self._request_hitl(request)
        return result if isinstance(result, str) and result else None

    def _show_hitl_request(self, request: dict[str, Any]) -> None:
        if request["kind"] == "credential":
            value, accepted = QInputDialog.getText(
                self.console, "Credencial para JARVIS", request["description"],
                QLineEdit.EchoMode.Password,
            )
            request["result"] = value.strip() if accepted else None
            request["event"].set()
            return

        if request["kind"] == "action":
            title = f"¿Autorizar a JARVIS a {request['action']}?"
            details = [request.get("details", "")]
        else:
            title = f"¿Autorizar la instalación de la habilidad «{request['name']}»?"
            details = [request.get("description", "")]
        if request.get("packages"):
            details.append("Paquetes de Python: " + ", ".join(request["packages"]))
        if request.get("keys"):
            details.append("Credenciales que solicitará: " + ", ".join(request["keys"]))
        box = QMessageBox(self.console)
        box.setWindowTitle("JARVIS solicita permiso")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(title)
        box.setInformativeText("\n\n".join(details) + "\n\nPuedes elegir Sí/No o responder por voz: «sí» / «no».")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        request["dialog"] = box
        self.listener.set_approval_callback(
            lambda decision: self.signals.hitl_voice_decision.emit(request, decision)
        )
        label = request.get("name", request.get("action", "acción sensible"))
        self._emit_log("info", f"Aprobación pendiente: {label}.")
        button = box.exec()
        self.listener.set_approval_callback(None)
        if not request["event"].is_set():
            request["result"] = button == QMessageBox.StandardButton.Yes
            request["event"].set()

    def _resolve_hitl_voice(self, request: dict[str, Any], approved: bool) -> None:
        if request["event"].is_set():
            return
        request["result"] = approved
        request["event"].set()
        dialog = request.get("dialog")
        if dialog is not None:
            button = QMessageBox.StandardButton.Yes if approved else QMessageBox.StandardButton.No
            dialog.done(int(button))
        self._emit_log("info", "Solicitud aprobada por voz." if approved else "Solicitud rechazada por voz.")

    def _expire_hitl_request(self, request: dict[str, Any]) -> None:
        if request["event"].is_set():
            return
        request["result"] = None
        request["event"].set()
        dialog = request.get("dialog")
        if dialog is not None:
            dialog.done(int(QMessageBox.StandardButton.No))
        self.listener.set_approval_callback(None)
        self._emit_log("info", "La solicitud de aprobación expiró y fue rechazada.")

    def _setup_tray(self) -> None:
        pix = QPixmap(32, 32)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QRadialGradient(16, 16, 14)
        grad.setColorAt(0.0, QColor(180, 248, 255))
        grad.setColorAt(0.6, QColor(0, 175, 255))
        grad.setColorAt(1.0, QColor(0, 90, 220, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(2, 2, 28, 28)
        p.end()

        self.tray = QSystemTrayIcon(QIcon(pix), self.app)
        self.tray.setToolTip("JARVIS Asistente de Escritorio")
        tray_menu = QMenu()
        self._tray_mic_action = QAction("Pausar micrófono", tray_menu)
        self._tray_mic_action.triggered.connect(self.toggle_microphone)
        tray_console = QAction("Ver consola de registros", tray_menu)
        tray_console.triggered.connect(self.show_console)
        tray_quit = QAction("Cerrar JARVIS", tray_menu)
        tray_quit.triggered.connect(self.shutdown)
        tray_menu.addAction(self._tray_mic_action)
        tray_menu.addAction(tray_console)
        tray_menu.addSeparator()
        tray_menu.addAction(tray_quit)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: Any) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_console()

    def _run_async_loop(self) -> None:
        asyncio.set_event_loop(self._async_loop)
        self._async_loop.run_forever()

    def _emit_log(self, category: str, message: str) -> None:
        _append_file_log(category, message)
        self.signals.log_entry.emit(category, message)

    def _on_state_ui(self, state: str, detail: str) -> None:
        self.orb.set_state(state, detail)
        self.console.update_state(state, detail)

    def _handle_wake(self) -> None:
        self.speaker.play_wake_chime()

    def _handle_barge_in(self) -> None:
        with self._turn_lock:
            self._current_turn_id += 1
            fut = self._active_future
            self._active_future = None
        self.speaker.stop()
        if fut is not None:
            try:
                fut.cancel()
            except Exception:
                pass

    def _handle_sleep(self) -> None:
        with self._turn_lock:
            self._current_turn_id += 1
            turn_id = self._current_turn_id
            fut = self._active_future
            self._active_future = None
        self.speaker.stop()
        if fut is not None:
            try:
                fut.cancel()
            except Exception:
                pass
        self._active_future = asyncio.run_coroutine_threadsafe(
            self._enter_sleep_async(turn_id), self._async_loop
        )

    async def _enter_sleep_async(self, turn_id: int) -> None:
        self.listener.set_busy(True)
        self.signals.state_changed.emit("speaking", "Entrando en modo de espera...")
        self.listener.set_tts_active(True)
        try:
            await asyncio.to_thread(self.speaker.speak_sync, "Entrando en modo de espera, señor.")
        finally:
            self.listener.set_tts_active(False)
            self.listener.set_busy(False)
            if turn_id == self._current_turn_id and not self.listener.is_paused():
                self.signals.state_changed.emit("sleep", "Modo sueño ('Jarvis')")

    def _handle_command(self, text: str) -> None:
        cmd = text.strip()
        if not cmd:
            return
        self._emit_log("user", cmd)
        with self._turn_lock:
            self._current_turn_id += 1
            turn_id = self._current_turn_id
            prev_fut = self._active_future
            if prev_fut is not None:
                try:
                    prev_fut.cancel()
                except Exception:
                    pass
            self.speaker.stop()
            self._active_future = asyncio.run_coroutine_threadsafe(
                self._process_command_async(cmd, turn_id), self._async_loop
            )

    async def _process_command_async(self, cmd: str, turn_id: int) -> None:
        self.listener.set_busy(True)
        self.signals.state_changed.emit("thinking", "Procesando orden...")

        async def _emit(event: dict[str, Any]) -> None:
            if turn_id != self._current_turn_id:
                return
            etype = event.get("type", "")
            if etype == "state":
                self.signals.state_changed.emit("thinking", str(event.get("detail", "Trabajando...")))
            elif etype == "console_info":
                self._emit_log("info", str(event.get("message", "")))
                self.signals.model_changed.emit(self.session.model_name)
            elif etype == "tool_start":
                self._emit_log("tool", f"-> {event.get('tool')}: {event.get('preview', '')}")
            elif etype == "tool_end":
                ok = event.get("ok", True)
                tag = "OK" if ok else "ERROR"
                res = event.get("result", {})
                err_note = f" ({res.get('error')})" if not ok and isinstance(res, dict) and res.get("error") else ""
                self._emit_log("tool" if ok else "error", f"<- {event.get('tool')} [{tag}]{err_note}")
            elif etype == "error":
                self._emit_log("error", str(event.get("message", "")))

        interrupted = False
        try:
            reply = await self.session.handle_user_message(cmd, _emit)
            if turn_id != self._current_turn_id:
                interrupted = True
                return
            self.signals.model_changed.emit(self.session.model_name)
            self._emit_log("assistant", reply)

            self.signals.state_changed.emit("speaking", "Respondiendo...")
            self.listener.set_tts_active(True)
            finished_normally = await asyncio.to_thread(self.speaker.speak_sync, reply)
            if not finished_normally or turn_id != self._current_turn_id:
                interrupted = True
        except asyncio.CancelledError:
            interrupted = True
        except Exception as exc:
            if turn_id == self._current_turn_id:
                err_msg = f"Error ejecutando comando: {exc}"
                self._emit_log("error", err_msg)
        finally:
            self.listener.set_tts_active(False)
            if turn_id == self._current_turn_id and not interrupted:
                self.listener.set_busy(False)
                if self.listener.is_paused():
                    self.signals.state_changed.emit("paused", "Micrófono en pausa")
                elif self.listener.is_sleeping():
                    self.signals.state_changed.emit("sleep", "Modo sueño ('Jarvis')")
                elif self.listener.is_active_session():
                    self.signals.state_changed.emit("listening", "Sesión activa: te escucho...")
                else:
                    self.signals.state_changed.emit("standby", "En espera ('Jarvis')")

    def toggle_microphone(self) -> None:
        new_paused = not self.listener.is_paused()
        self.listener.set_paused(new_paused)
        self.orb.set_mic_paused(new_paused)
        self.console.set_mic_paused(new_paused)
        self._tray_mic_action.setText("Reanudar micrófono" if new_paused else "Pausar micrófono")

    def show_console(self) -> None:
        self.console.show()
        self.console.raise_()
        self.console.activateWindow()

    def _open_web_console_when_ready(self, attempts_left: int = 30) -> None:
        if self._web_server is not None and self._web_server.started:
            opened = webbrowser.open(f"http://{HOST}:{PORT}")
            if not opened:
                self._emit_log("error", f"No se pudo abrir el navegador. Visita http://{HOST}:{PORT}")
            return
        if self._web_thread is not None and self._web_thread.is_alive() and attempts_left > 0:
            QTimer.singleShot(200, lambda: self._open_web_console_when_ready(attempts_left - 1))
            return
        self._emit_log("error", f"La consola web no inició en http://{HOST}:{PORT}; revisa si el puerto está ocupado.")

    def _start_web_console(self) -> None:
        try:
            import uvicorn

            config = uvicorn.Config(web_app, host=HOST, port=PORT, log_level="warning", access_log=False)
            self._web_server = uvicorn.Server(config)
            self._web_thread = threading.Thread(target=self._web_server.run, name="JarvisWebConsole", daemon=True)
            self._web_thread.start()
            QTimer.singleShot(100, self._open_web_console_when_ready)
            self._emit_log("info", f"Consola web local iniciando en http://{HOST}:{PORT}")
        except Exception as exc:
            self._emit_log("error", f"No se pudo iniciar la consola web local: {exc}")

    def start(self) -> int:
        self._emit_log("info", f"JARVIS iniciado. Modelo principal: {self.session.model_name}")
        if not get_groq_api_key():
            self._emit_log("error", "Falta GROQ_API_KEY en el archivo .env del proyecto. Pega tu clave gsk_... para activar el cerebro de JARVIS.")
        self._start_web_console()
        self.orb.show()
        self.listener.start()
        return self.app.exec()

    def shutdown(self) -> None:
        self._emit_log("info", "Cerrando JARVIS...")
        self.speaker.stop()
        self.listener.stop()
        BROWSER_MANAGER.shutdown()
        if self._web_server is not None:
            self._web_server.should_exit = True
            if self._web_thread is not None and self._web_thread.is_alive():
                self._web_thread.join(timeout=2.0)
        try:
            self._async_loop.call_soon_threadsafe(self._async_loop.stop)
        except Exception:
            pass
        self.tray.hide()
        self.app.quit()


def main() -> int:
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        return 0
    jarvis = JarvisDesktopApp()
    return jarvis.start()


if __name__ == "__main__":
    raise SystemExit(main())
