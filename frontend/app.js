(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const coreEl = $("jarvis-core");
  const stateBadgeEl = $("state-badge");
  const stateDetailEl = $("state-detail");
  const connPillEl = $("conn-pill");
  const connTextEl = $("conn-text");
  const chatFeedEl = $("chat-feed");
  const consoleBodyEl = $("console-body");
  const interimBarEl = $("interim-bar");
  const interimTextEl = $("interim-text");
  const micBtn = $("mic-btn");
  const chatForm = $("chat-form");
  const textInput = $("text-input");
  const sendBtn = $("send-btn");
  const muteBtn = $("mute-btn");
  const muteIcon = $("mute-icon");
  const muteLabel = $("mute-label");
  const stopSpeechBtn = $("stop-speech-btn");
  const modelSelect = $("model-select");
  const voiceSelect = $("voice-select");
  const resetBtn = $("reset-btn");
  const clearConsoleBtn = $("clear-console-btn");
  const apikeyBtn = $("apikey-btn");
  const apikeyModal = $("apikey-modal");
  const apikeyInput = $("apikey-input");
  const apikeyCancel = $("apikey-cancel");
  const apikeySave = $("apikey-save");

  const STATE_LABELS = {
    idle: "EN ESPERA",
    listening: "ESCUCHANDO",
    thinking: "PENSANDO",
    speaking: "HABLANDO",
    error: "ALERTA",
  };

  let ws = null;
  let reconnectTimer = null;
  let isBusy = false;
  let isListening = false;
  let isMuted = localStorage.getItem("jarvis_muted") === "true";
  let recognition = null;
  let availableVoices = [];
  let speechQueue = [];
  let isSpeaking = false;
  let currentUtteranceId = 0;

  // --- Core State Management ---
  function setCoreState(state, detail = "") {
    coreEl.classList.remove(
      "state-idle",
      "state-listening",
      "state-thinking",
      "state-speaking",
      "state-error"
    );
    const validState = STATE_LABELS[state] ? state : "idle";
    coreEl.classList.add(`state-${validState}`);
    stateBadgeEl.textContent = STATE_LABELS[validState];
    if (detail) {
      stateDetailEl.textContent = detail;
    } else if (validState === "idle") {
      stateDetailEl.textContent = "Sistema listo · Presiona Espacio o el micrófono";
    }
  }

  // --- Console Logger ---
  function nowTime() {
    return new Date().toLocaleTimeString("es-MX", { hour12: false });
  }

  function appendConsole(kind, htmlOrText, toolName = "") {
    const entry = document.createElement("div");
    entry.className = `log-entry log-${kind}`;

    const timeSpan = document.createElement("span");
    timeSpan.className = "log-time";
    timeSpan.textContent = `[${nowTime()}]`;
    entry.appendChild(timeSpan);

    if (toolName) {
      const toolSpan = document.createElement("span");
      toolSpan.className = "log-tool";
      toolSpan.textContent = `[${toolName}]`;
      entry.appendChild(toolSpan);
    }

    const textSpan = document.createElement("span");
    textSpan.className = "log-text";
    textSpan.textContent = htmlOrText;
    entry.appendChild(textSpan);

    consoleBodyEl.appendChild(entry);

    while (consoleBodyEl.children.length > 400) {
      consoleBodyEl.removeChild(consoleBodyEl.firstChild);
    }
    consoleBodyEl.scrollTop = consoleBodyEl.scrollHeight;
  }

  // --- Chat Feed ---
  function appendMessage(role, text, metaExtra = "") {
    const wrapper = document.createElement("div");
    wrapper.className = `msg ${role === "user" ? "msg-user" : "msg-jarvis"}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const who = role === "user" ? "USUARIO" : "J.A.R.V.I.S.";
    meta.textContent = `${who} · ${nowTime()}${metaExtra ? " · " + metaExtra : ""}`;

    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;

    wrapper.appendChild(meta);
    wrapper.appendChild(body);
    chatFeedEl.appendChild(wrapper);
    chatFeedEl.scrollTop = chatFeedEl.scrollHeight;
  }

  // --- Speech Synthesis (Natural Spanish Voice) ---
  function loadVoices() {
    if (!("speechSynthesis" in window)) return;
    const all = window.speechSynthesis.getVoices();
    if (!all.length) return;

    const esVoices = all.filter((v) => v.lang.toLowerCase().startsWith("es"));
    const pool = esVoices.length ? esVoices : all;

    // Score voices so es-MX Natural/Online/Google voices float to top
    const score = (v) => {
      let s = 0;
      const lang = v.lang.toLowerCase();
      const name = v.name.toLowerCase();
      if (lang === "es-mx") s += 50;
      else if (lang.startsWith("es")) s += 20;
      if (name.includes("natural") || name.includes("online")) s += 30;
      if (name.includes("google") || name.includes("dalia") || name.includes("jorge") || name.includes("sabina")) s += 20;
      if (name.includes("raul") || name.includes("paulina")) s += 10;
      return s;
    };

    availableVoices = [...pool].sort((a, b) => score(b) - score(a));

    const prevSaved = localStorage.getItem("jarvis_voice_name");
    voiceSelect.innerHTML = "";
    availableVoices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.name;
      opt.textContent = `${v.name} (${v.lang})`;
      voiceSelect.appendChild(opt);
    });

    if (prevSaved && availableVoices.some((v) => v.name === prevSaved)) {
      voiceSelect.value = prevSaved;
    } else if (availableVoices.length) {
      voiceSelect.value = availableVoices[0].name;
    }
  }

  function cleanTextForSpeech(rawText) {
    return rawText
      .replace(/```[\s\S]*?```/g, " Consulte la pantalla para ver el código. ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/https?:\/\/\S+/g, "enlace web")
      .replace(/\*\*|__|~~|#{1,6}\s*/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function splitIntoSpeechChunks(text, maxLen = 190) {
    const sentences = text.split(/(?<=[.!?])\s+/);
    const chunks = [];
    let current = "";
    for (const s of sentences) {
      if ((current + " " + s).trim().length <= maxLen) {
        current = (current + " " + s).trim();
      } else {
        if (current) chunks.push(current);
        if (s.length <= maxLen) {
          current = s;
        } else {
          // Hard split very long sentences on commas or spaces
          const words = s.split(" ");
          let piece = "";
          for (const w of words) {
            if ((piece + " " + w).trim().length <= maxLen) {
              piece = (piece + " " + w).trim();
            } else {
              if (piece) chunks.push(piece);
              piece = w;
            }
          }
          current = piece;
        }
      }
    }
    if (current) chunks.push(current);
    return chunks;
  }

  function stopSpeaking() {
    currentUtteranceId += 1;
    speechQueue = [];
    isSpeaking = false;
    stopSpeechBtn.classList.add("hidden");
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    if (!isListening && !isBusy) {
      setCoreState("idle");
    }
  }

  function speakNextChunk(utteranceId) {
    if (utteranceId !== currentUtteranceId) return;
    if (!speechQueue.length || isMuted) {
      isSpeaking = false;
      stopSpeechBtn.classList.add("hidden");
      if (!isListening && !isBusy) {
        setCoreState("idle");
      }
      return;
    }

    const chunk = speechQueue.shift();
    const utter = new SpeechSynthesisUtterance(chunk);
    utter.lang = "es-MX";
    utter.rate = 1.04;
    utter.pitch = 0.96;

    const chosen = availableVoices.find((v) => v.name === voiceSelect.value) || availableVoices[0];
    if (chosen) {
      utter.voice = chosen;
      utter.lang = chosen.lang;
    }

    utter.onstart = () => {
      if (utteranceId !== currentUtteranceId) return;
      isSpeaking = true;
      stopSpeechBtn.classList.remove("hidden");
      setCoreState("speaking", "Respondiendo por voz...");
    };

    utter.onend = () => {
      if (utteranceId !== currentUtteranceId) return;
      speakNextChunk(utteranceId);
    };

    utter.onerror = () => {
      if (utteranceId !== currentUtteranceId) return;
      speakNextChunk(utteranceId);
    };

    window.speechSynthesis.speak(utter);
  }

  function speakText(rawText) {
    if (isMuted || !("speechSynthesis" in window)) return;
    const cleaned = cleanTextForSpeech(rawText);
    if (!cleaned) return;

    stopSpeaking();
    currentUtteranceId += 1;
    const myId = currentUtteranceId;
    speechQueue = splitIntoSpeechChunks(cleaned);
    speakNextChunk(myId);
  }

  function updateMuteUI() {
    if (isMuted) {
      muteBtn.classList.add("muted");
      muteIcon.textContent = "🔇";
      muteLabel.textContent = "SILENCIADO";
    } else {
      muteBtn.classList.remove("muted");
      muteIcon.textContent = "🔊";
      muteLabel.textContent = "VOZ ACTIVA";
    }
  }

  // --- Web Speech Recognition (es-MX) ---
  function initSpeechRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      micBtn.title = "Tu navegador no soporta Web Speech API (usa Chrome o Edge)";
      appendConsole("stderr", "Web Speech API no disponible en este navegador. Usa Chrome/Edge para voz o escribe abajo.");
      return null;
    }

    const rec = new SpeechRec();
    rec.lang = "es-MX";
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;

    let finalTranscript = "";

    rec.onstart = () => {
      isListening = true;
      finalTranscript = "";
      micBtn.classList.add("active");
      interimBarEl.classList.remove("hidden");
      interimTextEl.textContent = "Escuchando en español (es-MX)...";
      setCoreState("listening", "Escuchando tu voz...");
    };

    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        if (res.isFinal) {
          finalTranscript += res[0].transcript + " ";
        } else {
          interim += res[0].transcript;
        }
      }
      const preview = (finalTranscript + interim).trim();
      interimTextEl.textContent = preview || "Escuchando...";
    };

    rec.onerror = (event) => {
      isListening = false;
      micBtn.classList.remove("active");
      interimBarEl.classList.add("hidden");
      if (event.error !== "aborted" && event.error !== "no-speech") {
        appendConsole("stderr", `Error de micrófono (${event.error}). Verifica permisos del navegador.`, "VOZ");
        setCoreState("error", `Error de micrófono: ${event.error}`);
        setTimeout(() => {
          if (!isBusy && !isListening && !isSpeaking) setCoreState("idle");
        }, 2000);
      } else if (!isBusy && !isSpeaking) {
        setCoreState("idle");
      }
    };

    rec.onend = () => {
      isListening = false;
      micBtn.classList.remove("active");
      interimBarEl.classList.add("hidden");

      const spoken = finalTranscript.trim();
      if (spoken) {
        sendUserCommand(spoken);
      } else if (!isBusy && !isSpeaking) {
        setCoreState("idle");
      }
    };

    return rec;
  }

  function toggleListening() {
    if (!recognition) {
      recognition = initSpeechRecognition();
      if (!recognition) return;
    }

    if (isListening) {
      recognition.stop();
      return;
    }

    // Interrupt JARVIS speech if the user starts talking
    if (isSpeaking) {
      stopSpeaking();
    }

    if (isBusy) {
      appendConsole("info", "Espera un momento, JARVIS está procesando la orden actual.");
      return;
    }

    try {
      recognition.start();
    } catch {
      // Ignore InvalidStateError if already starting
    }
  }

  // --- WebSocket & Messaging ---
  function setConnected(online, detailText = "") {
    connPillEl.classList.remove("online", "offline");
    connPillEl.classList.add(online ? "online" : "offline");
    connTextEl.textContent = detailText || (online ? "EN LÍNEA" : "DESCONECTADO");
  }

  function sendUserCommand(text) {
    const clean = text.trim();
    if (!clean) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      appendConsole("error", "No hay conexión activa con el servidor FastAPI.");
      return;
    }
    if (isBusy) {
      appendConsole("info", "JARVIS está ejecutando otra tarea. Espera a que termine.");
      return;
    }

    stopSpeaking();
    appendMessage("user", clean);
    isBusy = true;
    sendBtn.disabled = true;
    setCoreState("thinking", "Procesando instrucción...");

    ws.send(
      JSON.stringify({
        type: "message",
        text: clean,
        model: modelSelect.value,
      })
    );
  }

  async function loadModels(preferredDefault = "") {
    try {
      const resp = await fetch("/api/models");
      if (!resp.ok) return;
      const data = await resp.json();
      const models = data.models || [];
      if (!models.length) return;
      modelSelect.innerHTML = "";
      models.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        modelSelect.appendChild(opt);
      });
      const target = preferredDefault || data.default;
      if (target && models.includes(target)) {
        modelSelect.value = target;
      }
    } catch {
      // Keep default option
    }
  }

  function connectWebSocket() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }

    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/jarvis`);

    ws.onopen = () => {
      setConnected(true, "EN LÍNEA");
      appendConsole("ok", "Conexión establecida con el núcleo JARVIS.");
    };

    ws.onclose = () => {
      isBusy = false;
      sendBtn.disabled = false;
      setConnected(false, "RECONECTANDO...");
      setCoreState("error", "Conexión perdida · Reconectando...");
      reconnectTimer = setTimeout(connectWebSocket, 2500);
    };

    ws.onerror = () => {
      setConnected(false, "ERROR WS");
    };

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);

      switch (msg.type) {
        case "ready": {
          loadModels(msg.model);
          if (!msg.has_api_key) {
            setConnected(true, "FALTA API KEY");
            appendConsole(
              "error",
              "GROQ_API_KEY no detectada. Haz clic en '⚙ API KEY' arriba para configurarla."
            );
          } else {
            setConnected(true, "EN LÍNEA");
            appendConsole("ok", `Núcleo listo · Modelo: ${msg.model} · Workspace: ${msg.workspace}`);
          }
          break;
        }

        case "state": {
          if (!isListening && !isSpeaking) {
            setCoreState(msg.state, msg.detail || "");
          }
          break;
        }

        case "tool_start": {
          appendConsole("cmd", msg.preview || JSON.stringify(msg.args), msg.tool);
          break;
        }

        case "tool_output": {
          const streamKind = msg.stream === "stderr" ? "stderr" : "stdout";
          appendConsole(streamKind, msg.line || "", msg.tool);
          break;
        }

        case "tool_end": {
          const ok = Boolean(msg.ok);
          const exitCode =
            msg.result && msg.result.exit_code !== undefined
              ? ` (exit=${msg.result.exit_code})`
              : "";
          const errMsg = !ok && msg.result && msg.result.error ? `: ${msg.result.error}` : "";
          appendConsole(
            ok ? "ok" : "error",
            `${ok ? "Completado" : "Finalizado con error"}${exitCode}${errMsg}`,
            msg.tool
          );
          break;
        }

        case "console_info": {
          appendConsole("info", msg.message || "");
          break;
        }

        case "error": {
          isBusy = false;
          sendBtn.disabled = false;
          appendConsole("error", msg.message || "Error desconocido");
          setCoreState("error", "Ocurrió un error");
          break;
        }

        case "assistant_reply": {
          isBusy = false;
          sendBtn.disabled = false;
          const replyText = msg.text || "";
          appendMessage("jarvis", replyText, msg.model || "");
          if (!isMuted) {
            speakText(replyText);
          } else if (!isListening) {
            setCoreState("idle");
          }
          break;
        }
      }
    };
  }

  // --- Live System Telemetry ---
  async function refreshTelemetry() {
    try {
      const resp = await fetch("/api/system");
      if (!resp.ok) return;
      const data = await resp.json();
      $("tele-cpu").textContent = `${data.cpu?.percent ?? "--"}%`;
      $("tele-ram").textContent = `${data.ram?.percent ?? "--"}%`;

      const disks = data.disks || [];
      const diskC = disks.find((d) => (d.drive || "").toUpperCase().startsWith("C"));
      const diskE = disks.find((d) => (d.drive || "").toUpperCase().startsWith("E"));

      $("tele-disk-c").textContent = diskC ? `${diskC.free_gb} GB libres` : "--";
      $("tele-disk-e").textContent = diskE ? `${diskE.free_gb} GB libres` : "--";
    } catch {
      // Ignore transient poll errors
    }
  }

  function updateClock() {
    $("tele-clock").textContent = new Date().toLocaleTimeString("es-MX", { hour12: false });
  }

  // --- Event Listeners ---
  micBtn.addEventListener("click", toggleListening);

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = textInput.value.trim();
    if (!val) return;
    textInput.value = "";
    sendUserCommand(val);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.getAttribute("data-prompt") || "";
      if (prompt) sendUserCommand(prompt);
    });
  });

  muteBtn.addEventListener("click", () => {
    isMuted = !isMuted;
    localStorage.setItem("jarvis_muted", String(isMuted));
    if (isMuted) stopSpeaking();
    updateMuteUI();
  });

  stopSpeechBtn.addEventListener("click", stopSpeaking);

  voiceSelect.addEventListener("change", () => {
    localStorage.setItem("jarvis_voice_name", voiceSelect.value);
  });

  modelSelect.addEventListener("change", () => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "set_model", model: modelSelect.value }));
    }
  });

  resetBtn.addEventListener("click", () => {
    stopSpeaking();
    chatFeedEl.innerHTML = "";
    appendMessage("jarvis", "Memoria reiniciada, señor. ¿En qué puedo ayudarle ahora?");
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "reset" }));
    }
  });

  clearConsoleBtn.addEventListener("click", () => {
    consoleBodyEl.innerHTML = "";
    appendConsole("info", "Consola limpiada.");
  });

  // Spacebar shortcut to trigger microphone (when not typing in inputs)
  document.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat) return;
    if (!apikeyModal.classList.contains("hidden")) return;

    const active = document.activeElement;
    const tag = active ? active.tagName.toUpperCase() : "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      return;
    }

    e.preventDefault();
    // Avoid double-toggle if Space was pressed while micBtn itself has focus
    if (active === micBtn) {
      micBtn.blur();
    }
    toggleListening();
  });

  // API Key Modal
  apikeyBtn.addEventListener("click", () => {
    apikeyInput.value = "";
    apikeyModal.classList.remove("hidden");
    apikeyInput.focus();
  });

  apikeyCancel.addEventListener("click", () => {
    apikeyModal.classList.add("hidden");
  });

  apikeySave.addEventListener("click", async () => {
    const key = apikeyInput.value.trim();
    if (!key) return;
    try {
      const resp = await fetch("/api/config/apikey", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      });
      const data = await resp.json();
      if (resp.ok && data.ok) {
        apikeyModal.classList.add("hidden");
        setConnected(true, "EN LÍNEA");
        appendConsole("ok", "GROQ_API_KEY guardada en E:\\Jarvis\\.env.");
        loadModels();
      } else {
        appendConsole("error", data.error || "No se pudo guardar la clave API.");
      }
    } catch (err) {
      appendConsole("error", `Error al guardar clave: ${err}`);
    }
  });

  // --- Bootstrap ---
  updateMuteUI();
  updateClock();
  setInterval(updateClock, 1000);
  refreshTelemetry();
  setInterval(refreshTelemetry, 5000);

  if ("speechSynthesis" in window) {
    loadVoices();
    window.speechSynthesis.onvoiceschanged = loadVoices;
  }

  recognition = initSpeechRecognition();
  connectWebSocket();
})();
