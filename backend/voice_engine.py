from __future__ import annotations

import asyncio
import collections
import json
import math
import re
import threading
import time
import unicodedata
import uuid
import wave
from pathlib import Path
from typing import Callable

import edge_tts
import numpy as np
import pygame
import sounddevice as sd
from vosk import KaldiRecognizer, Model, SetLogLevel

from .config import TMP_DIR, TTS_VOICE, VOSK_MODEL_DIR

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 1600  # 100ms chunks -> 10 Hz callbacks, lightweight CPU
WAKE_CHIME_PATH = TMP_DIR / "wake_chime.wav"

WAKE_WORDS = (
    "jarvis",
    "jervis",
    "charvis",
    "george",
    "yarvis",
    "harvis",
    "jarbis",
    "yarbis",
    "llarvis",
    "garvis",
    "jarvi",
    "jarves",
    "gervis",
    "sarvis",
)
WAKE_GROUP = "|".join(WAKE_WORDS)

WAKE_WORDS_PATTERN = re.compile(rf"\b({WAKE_GROUP})\b", re.IGNORECASE)

SLEEP_COMMAND_PATTERN = re.compile(
    rf"(?:\b(?:{WAKE_GROUP})\b[\s,.:;-]*\b(?:duerme|duermete|descansa|reposa|a dormir|modo sueno|modo espera)\b)"
    rf"|(?:\b(?:duerme|duermete|descansa|reposa|buenas noches)\b[\s,.:;-]*\b(?:{WAKE_GROUP})\b)"
    rf"|(?:\b(?:modo sueno|modo reposo)\b)",
    re.IGNORECASE,
)

BARGE_IN_STOP_ONLY_PATTERN = re.compile(
    rf"^(?:(?:oye|hey)\s+)?(?:(?:{WAKE_GROUP}|alto|espera|para|detente|callate|silencio|basta)[\s,.:;!?¡¿-]*)+$",
    re.IGNORECASE,
)

BARGE_IN_PREFIX_STRIP_PATTERN = re.compile(
    rf"^(?:(?:oye|hey)\s+)?(?:{WAKE_GROUP}|alto|espera|para|detente|callate|silencio)\b[\s,.:;!?¡¿-]*",
    re.IGNORECASE,
)

APPROVE_PATTERN = re.compile(
    r"\b(si|adelante|aprueba|aprobado|apruebo|acepto|aceptar|dale|hazlo|procede|claro|por supuesto|ok|okay|listo|afirmativo)\b",
    re.IGNORECASE,
)
REJECT_PATTERN = re.compile(
    r"\b(no|cancela|cancelar|rechaza|rechazar|detente|alto|espera|negativo|olvida|olvidalo)\b",
    re.IGNORECASE,
)


def parse_approval_transcript(transcript: str) -> bool | None:
    """Return True for explicit approval, False for rejection, or None if ambiguous."""
    norm = _strip_accents(transcript).lower().strip()
    if not norm:
        return None
    if REJECT_PATTERN.search(norm) and not APPROVE_PATTERN.search(norm):
        return False
    if APPROVE_PATTERN.search(norm):
        return True
    if REJECT_PATTERN.search(norm):
        return False
    return None


def _strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"
    )


def extract_wake_command(transcript: str) -> tuple[bool, str]:
    """Return (wake_detected, remaining_command_text)."""
    norm = _strip_accents(transcript).lower().strip()
    match = WAKE_WORDS_PATTERN.search(norm)
    if not match:
        return False, ""

    end_idx = match.end()
    remainder = transcript[end_idx:].lstrip(" ,.:;!?¡¿-")
    return True, remainder.strip()


def is_sleep_command(transcript: str) -> bool:
    """Detect sleep commands like 'Jarvis duerme', 'Jervis duerme', 'descansa Jarvis', etc."""
    norm = _strip_accents(transcript).lower().strip()
    return bool(SLEEP_COMMAND_PATTERN.search(norm))


def parse_barge_in_transcript(transcript: str) -> tuple[bool, str]:
    """Return (stop_only, command_text) for speech captured while interrupting JARVIS."""
    norm = _strip_accents(transcript).lower().strip()
    if not norm:
        return True, ""
    if BARGE_IN_STOP_ONLY_PATTERN.match(norm):
        return True, ""
    cleaned = BARGE_IN_PREFIX_STRIP_PATTERN.sub("", transcript).strip(" ,.:;!?¡¿-")
    return False, (cleaned or transcript.strip())


def clean_text_for_speech(text: str) -> str:
    """Clean markdown, code blocks, and noisy symbols so edge-tts sounds natural."""
    if not text:
        return ""

    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    cleaned = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", "el enlace", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"[*_~#>]+", " ", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-•+]\s+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if not cleaned:
        return "Listo, señor. He completado la operación."
    return cleaned


def _ensure_wake_chime() -> Path:
    if WAKE_CHIME_PATH.exists():
        return WAKE_CHIME_PATH

    sr_rate = 22050
    dur = 0.28
    t = np.linspace(0, dur, int(sr_rate * dur), endpoint=False)

    env1 = np.exp(-t * 14.0) * (t < 0.14)
    t2 = np.maximum(0.0, t - 0.075)
    env2 = np.exp(-t2 * 12.0) * (t >= 0.075)
    wave_sig = 0.22 * np.sin(2 * math.pi * 880.0 * t) * env1 + 0.24 * np.sin(2 * math.pi * 1318.5 * t) * env2
    pcm = np.clip(wave_sig * 32767.0, -32768, 32767).astype(np.int16)

    WAKE_CHIME_PATH.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(WAKE_CHIME_PATH), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr_rate)
        wf.writeframes(pcm.tobytes())

    return WAKE_CHIME_PATH


class VoiceSpeaker:
    """Synthesizes natural es-MX speech with edge-tts and plays audio with pygame (interruptible)."""

    def __init__(self, on_level: Callable[[float], None] | None = None) -> None:
        self._on_level = on_level
        self._lock = threading.Lock()
        self._stop_requested = False
        self._mixer_ready = False
        self._chime_sound: pygame.mixer.Sound | None = None
        self._is_playing = False

    def _ensure_mixer(self) -> bool:
        if self._mixer_ready and pygame.mixer.get_init():
            return True
        try:
            pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=1024)
            self._mixer_ready = True
            chime_path = _ensure_wake_chime()
            self._chime_sound = pygame.mixer.Sound(str(chime_path))
            self._chime_sound.set_volume(0.45)
            return True
        except Exception:
            return False

    def play_wake_chime(self) -> None:
        if not self._ensure_mixer():
            return
        try:
            if self._chime_sound is not None:
                self._chime_sound.play()
        except Exception:
            pass

    def is_playing(self) -> bool:
        return self._is_playing

    def stop(self) -> None:
        self._stop_requested = True
        self._is_playing = False
        try:
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
        except Exception:
            pass
        if self._on_level:
            self._on_level(0.0)

    def speak_sync(self, text: str) -> bool:
        """Speak text synchronously; returns True if finished normally, False if interrupted."""
        spoken = clean_text_for_speech(text)
        if not spoken:
            return True

        with self._lock:
            self._stop_requested = False
            if not self._ensure_mixer():
                return True

            mp3_path = TMP_DIR / f"tts_{uuid.uuid4().hex[:10]}.mp3"
            interrupted = False
            try:
                asyncio.run(self._synthesize_to_file(spoken, mp3_path))
                if self._stop_requested or not mp3_path.exists():
                    return False

                pygame.mixer.music.load(str(mp3_path))
                pygame.mixer.music.play()
                self._is_playing = True

                phase = 0.0
                while pygame.mixer.music.get_busy():
                    if self._stop_requested:
                        interrupted = True
                        break
                    if self._on_level:
                        level = 0.45 + 0.35 * math.sin(phase) + 0.20 * math.sin(phase * 2.3)
                        self._on_level(max(0.1, min(1.0, level)))
                    phase += 0.42
                    time.sleep(0.03)

                if self._stop_requested:
                    interrupted = True
                if self._on_level:
                    self._on_level(0.0)
                return not interrupted
            finally:
                self._is_playing = False
                try:
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
                except Exception:
                    pass
                try:
                    if mp3_path.exists():
                        mp3_path.unlink()
                except OSError:
                    pass

    @staticmethod
    async def _synthesize_to_file(text: str, out_path: Path) -> None:
        comm = edge_tts.Communicate(text=text, voice=TTS_VOICE, rate="+4%")
        await comm.save(str(out_path))


class VoiceListener:
    """Always-on microphone listener with Barge-In, Continuous Active Session, and Sleep Mode."""

    def __init__(
        self,
        on_wake: Callable[[], None],
        on_command: Callable[[str], None],
        on_barge_in: Callable[[], None],
        on_sleep: Callable[[], None],
        on_state: Callable[[str, str], None],
        on_log: Callable[[str, str], None],
    ) -> None:
        self._on_wake = on_wake
        self._on_command = on_command
        self._on_barge_in = on_barge_in
        self._on_sleep = on_sleep
        self._on_state = on_state
        self._on_log = on_log

        self._running = False
        self._paused = False
        self._sleeping = False
        self._active_session = False
        self._busy_processing = False
        self._tts_active = False
        self._tts_started_at = 0.0
        self._tts_cooldown_until = 0.0
        self._reset_playback_floor = False
        self._manual_wake_requested = False
        self._approval_callback: Callable[[bool], None] | None = None
        self._approval_lock = threading.Lock()

        self._thread: threading.Thread | None = None
        self._vosk_model: Model | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="JarvisVoiceListener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.5)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        if paused:
            self._on_state("paused", "Micrófono en pausa")
            self._on_log("info", "Micrófono pausado por el usuario.")
        else:
            if not self._busy_processing:
                if self._sleeping:
                    self._on_state("sleep", "Modo sueño ('Jarvis')")
                elif self._active_session:
                    self._on_state("listening", "Sesión activa: te escucho...")
                else:
                    self._on_state("standby", "En espera ('Jarvis')")
            self._on_log("info", "Micrófono reanudado.")

    def is_paused(self) -> bool:
        return self._paused

    def is_sleeping(self) -> bool:
        return self._sleeping

    def is_active_session(self) -> bool:
        return self._active_session

    def set_tts_active(self, active: bool) -> None:
        self._tts_active = active
        if active:
            self._tts_started_at = time.monotonic()
            self._reset_playback_floor = True
        else:
            self._tts_cooldown_until = time.monotonic() + 0.30

    def set_busy(self, busy: bool) -> None:
        self._busy_processing = busy

    def set_approval_callback(self, callback: Callable[[bool], None] | None) -> None:
        with self._approval_lock:
            self._approval_callback = callback

    def trigger_manual_listen(self) -> None:
        if self._paused:
            self._paused = False
        self._sleeping = False
        self._active_session = True
        if not self._busy_processing:
            self._manual_wake_requested = True

    def _recognize_pcm(self, pcm_bytes: bytes) -> str:
        if not pcm_bytes:
            return ""
        if self._vosk_model is None:
            return ""
        try:
            recognizer = KaldiRecognizer(self._vosk_model, SAMPLE_RATE)
            recognizer.SetWords(False)
            recognizer.AcceptWaveform(pcm_bytes)
            result = json.loads(recognizer.FinalResult())
            return str(result.get("text", "")).strip()
        except Exception as exc:
            self._on_log("error", f"Error reconociendo audio localmente: {exc}")
            return ""

    def _run_loop(self) -> None:
        audio_q: collections.deque[np.ndarray] = collections.deque(maxlen=300)

        def _callback(indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
            if not self._running:
                return
            audio_q.append(indata[:, 0].copy())

        try:
            SetLogLevel(-1)
            self._on_log("info", f"Cargando modelo de voz local: {VOSK_MODEL_DIR}")
            self._vosk_model = Model(str(VOSK_MODEL_DIR))
            self._on_log("info", "Reconocimiento de voz local listo; el audio permanece en este equipo.")
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK_SAMPLES,
                callback=_callback,
            ):
                self._on_log("info", "Micrófono listo (Vosk local, 16 kHz, Barge-In activo).")
                self._run_vad_state_machine(audio_q)
        except Exception as exc:
            self._on_log("error", f"No se pudo abrir el micrófono: {exc}")
            self._on_state("paused", "Micrófono no disponible")

    def _run_vad_state_machine(self, audio_q: collections.deque[np.ndarray]) -> None:
        noise_floor = 180.0
        playback_floor = 320.0
        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=7)  # 0.7s pre-roll

        recording = False
        barge_in_recording = False
        barge_in_hits = 0
        recorded_chunks: list[np.ndarray] = []
        silence_chunks = 0

        while self._running:
            if self._manual_wake_requested and not self._busy_processing:
                self._manual_wake_requested = False
                audio_q.clear()
                pre_roll.clear()
                recording = False
                barge_in_recording = False
                barge_in_hits = 0
                recorded_chunks = []
                silence_chunks = 0
                self._sleeping = False
                self._active_session = True
                self._on_wake()
                self._on_state("listening", "Sesión activa: te escucho...")
                self._on_log("info", "Activación manual: sesión continua activa.")

            if not audio_q:
                time.sleep(0.025)
                continue

            chunk = audio_q.popleft()

            if self._paused:
                pre_roll.clear()
                recording = False
                barge_in_recording = False
                barge_in_hits = 0
                recorded_chunks = []
                silence_chunks = 0
                continue

            rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))

            # --- BARGE-IN MONITORING WHILE JARVIS IS SPEAKING ---
            if self._tts_active:
                if self._reset_playback_floor:
                    playback_floor = max(220.0, noise_floor * 1.4)
                    self._reset_playback_floor = False
                # Track speaker echo baseline during TTS without muting mic
                elapsed_tts = time.monotonic() - self._tts_started_at
                if elapsed_tts < 0.35:
                    # Initial playback bleed calibration window
                    playback_floor = max(playback_floor, 0.7 * playback_floor + 0.3 * rms)
                    pre_roll.append(chunk)
                    continue

                barge_threshold = max(noise_floor * 3.4, playback_floor * 1.85, 900.0)
                if not barge_in_recording:
                    if rms < barge_threshold * 0.85:
                        playback_floor = 0.92 * playback_floor + 0.08 * rms
                    pre_roll.append(chunk)
                    if rms >= barge_threshold:
                        barge_in_hits += 1
                    else:
                        barge_in_hits = 0

                    # Require 2 consecutive 100ms chunks (~200ms) above speaker threshold to trigger Barge-In
                    if barge_in_hits >= 2:
                        barge_in_hits = 0
                        barge_in_recording = True
                        recording = True
                        recorded_chunks = list(pre_roll)
                        silence_chunks = 0
                        self._tts_active = False
                        self._busy_processing = False
                        self._sleeping = False
                        self._active_session = True
                        self._on_log("wake", "Interrupción detectada (Barge-In): deteniendo voz...")
                        self._on_barge_in()
                        self._on_state("listening", "Te escucho (interrumpido)...")
                continue

            # Brief post-TTS cooldown only if we didn't just trigger barge-in
            if time.monotonic() < self._tts_cooldown_until and not recording:
                pre_roll.clear()
                continue

            # Ignore mic while thinking/running tools unless speaking or awaiting HITL voice approval
            with self._approval_lock:
                awaiting_approval = self._approval_callback is not None
            if self._busy_processing and not recording and not awaiting_approval:
                pre_roll.clear()
                continue

            threshold = max(240.0, min(noise_floor * 2.5, 2200.0))

            if not recording:
                if rms < threshold * 0.9:
                    noise_floor = 0.96 * noise_floor + 0.04 * rms
                pre_roll.append(chunk)

                if rms >= threshold:
                    recording = True
                    recorded_chunks = list(pre_roll)
                    silence_chunks = 0
            else:
                recorded_chunks.append(chunk)
                if rms < threshold * 0.78:
                    silence_chunks += 1
                else:
                    silence_chunks = 0

                is_active_listen = self._active_session and not self._sleeping
                max_chunks = 200 if is_active_listen else 100
                end_silence_limit = 10 if is_active_listen else 8  # 1.0s or 0.8s silence

                if silence_chunks >= end_silence_limit or len(recorded_chunks) >= max_chunks:
                    pcm_bytes = np.concatenate(recorded_chunks).tobytes()
                    was_barge_in = barge_in_recording
                    recording = False
                    barge_in_recording = False
                    barge_in_hits = 0
                    recorded_chunks = []
                    silence_chunks = 0
                    pre_roll.clear()

                    if len(pcm_bytes) < int(SAMPLE_RATE * 2 * 0.35):
                        continue

                    transcript = self._recognize_pcm(pcm_bytes)
                    if not transcript:
                        if was_barge_in:
                            self._on_state("listening", "Sesión activa: te escucho...")
                        continue

                    # 0. Check if we are currently waiting for explicit HITL approval by voice
                    with self._approval_lock:
                        approval_cb = self._approval_callback
                    if approval_cb is not None:
                        decision = parse_approval_transcript(transcript)
                        if decision is not None:
                            self._on_log("wake", f"Respuesta de aprobación por voz: \"{transcript}\" -> {'APROBADO' if decision else 'CANCELADO'}")
                            with self._approval_lock:
                                self._approval_callback = None
                            approval_cb(decision)
                        continue

                    # 1. Check sleep command ("Jarvis duerme", "Jervis duerme", "descansa Jarvis", etc.)
                    if is_sleep_command(transcript):
                        if not self._sleeping:
                            self._on_log("wake", f"Comando de reposo detectado: \"{transcript}\"")
                            self._active_session = False
                            self._sleeping = True
                            self._on_sleep()
                        continue

                    # 2. If in sleep or standby mode: ONLY wake on "Jarvis" (or phonetic variants)
                    if self._sleeping or not self._active_session:
                        woke, inline_cmd = extract_wake_command(transcript)
                        if woke:
                            self._on_log("wake", f"Wake word detectado: \"{transcript}\"")
                            self._sleeping = False
                            self._active_session = True
                            self._on_wake()
                            if len(inline_cmd) >= 2:
                                self._on_command(inline_cmd)
                            else:
                                self._on_state("listening", "Sesión activa: te escucho...")
                        # Otherwise silently ignore ambient speech in sleep/standby mode
                        continue

                    # 3. Continuous Active Session ("Despierto"): process speech directly without wake word
                    if was_barge_in:
                        stop_only, barge_cmd = parse_barge_in_transcript(transcript)
                        if stop_only:
                            self._on_log("info", f"Voz detenida (\"{transcript}\"). Esperando nueva orden...")
                            self._on_state("listening", "Sesión activa: te escucho...")
                            continue
                        self._on_command(barge_cmd)
                    else:
                        woke2, trimmed = extract_wake_command(transcript)
                        final_cmd = trimmed if (woke2 and trimmed) else transcript
                        self._on_command(final_cmd)
