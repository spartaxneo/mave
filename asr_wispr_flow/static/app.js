// Wispr Flow Pro — Metal GPU Accelerated Real-Time Dictation Client
let ws = null;
let audioContext = null;
let mediaStream = null;
let scriptProcessor = null;
let analyser = null;
let isRecording = false;

// State
let currentTask = "transcribe";
let currentLanguage = "auto";
let currentStyle = localStorage.getItem("wispr_style") || "clean";
let autoPaste = localStorage.getItem("wispr_auto_paste") === "true";
let customWords = JSON.parse(localStorage.getItem("wispr_custom_words") || '["Kubernetes", "PyTorch", "Qwen", "MLX", "Wispr Flow"]');
let vadThreshold = parseFloat(localStorage.getItem("wispr_vad_threshold") || "0.65");
let minSilenceMs = parseInt(localStorage.getItem("wispr_min_silence") || "850");

// Continuous Flowing Document State (Exact Wispr Flow UX)
let fullDocumentText = "";
let currentInterimText = "";
let recordingStartTime = 0;
let durationInterval = null;
let animationFrameId = null;

// DOM Elements
const micBtn = document.getElementById("micBtn");
const flowPill = document.getElementById("flowPill");
const pillStateText = document.getElementById("pillStateText");
const vadFill = document.getElementById("vadFill");
const vadVal = document.getElementById("vadVal");
const connectionStatus = document.getElementById("connectionStatus");
const waveformCanvas = document.getElementById("waveformCanvas");
const canvasCtx = waveformCanvas.getContext("2d");

const modeTranscribe = document.getElementById("modeTranscribe");
const modeTranslate = document.getElementById("modeTranslate");
const langSelect = document.getElementById("langSelect");

const dictationPad = document.getElementById("dictationPad");
const placeholder = document.getElementById("placeholder");
const finalParagraphs = document.getElementById("finalParagraphs");
const interimStream = document.getElementById("interimStream");

const hudLatency = document.getElementById("hudLatency");
const hudWords = document.getElementById("hudWords");
const hudWpm = document.getElementById("hudWpm");
const hudDuration = document.getElementById("hudDuration");
const hudTargetApp = document.getElementById("hudTargetApp");
const specModeDisplay = document.getElementById("specModeDisplay");

const copyBtn = document.getElementById("copyBtn");
const clearBtn = document.getElementById("clearBtn");
const downloadBtn = document.getElementById("downloadBtn");
const dropZone = document.getElementById("dropZone");
const fileInput = document.getElementById("fileInput");
const toast = document.getElementById("toast");

const autoPasteToggle = document.getElementById("autoPasteToggle");
const openSettingsBtn = document.getElementById("openSettingsBtn");
const closeSettingsBtn = document.getElementById("closeSettingsBtn");
const settingsModal = document.getElementById("settingsModal");
const saveSettingsBtn = document.getElementById("saveSettingsBtn");

const openCommandsBtn = document.getElementById("openCommandsBtn");
const closeCommandsBtn = document.getElementById("closeCommandsBtn");
const commandsModal = document.getElementById("commandsModal");

const dictInput = document.getElementById("dictInput");
const addWordBtn = document.getElementById("addWordBtn");
const tagsList = document.getElementById("tagsList");
const vadSlider = document.getElementById("vadSlider");
const vadSliderVal = document.getElementById("vadSliderVal");
const silenceSlider = document.getElementById("silenceSlider");
const silenceSliderVal = document.getElementById("silenceSliderVal");

const styleTabs = document.querySelectorAll(".style-tab");

// Initialize UI
autoPasteToggle.checked = autoPaste;
updateTargetAppBadge();
renderTags();
vadSlider.value = vadThreshold;
vadSliderVal.textContent = vadThreshold.toFixed(2);
silenceSlider.value = minSilenceMs;
silenceSliderVal.textContent = `${minSilenceMs} ms`;

styleTabs.forEach(tab => {
  if (tab.dataset.style === currentStyle) {
    tab.classList.add("active");
    specModeDisplay.textContent = tab.textContent.trim();
  } else {
    tab.classList.remove("active");
  }
});

function updateTargetAppBadge() {
  if (autoPaste) {
    hudTargetApp.textContent = "Mac Active App (Auto-Paste)";
    hudTargetApp.className = "stat-value highlight-cyan";
  } else {
    hudTargetApp.textContent = "Local Dictation";
    hudTargetApp.className = "stat-value";
  }
}

// Render the unified continuous document
function renderDocument() {
  if (!fullDocumentText && !currentInterimText) {
    placeholder.style.display = isRecording ? "none" : "flex";
    finalParagraphs.innerHTML = "";
    interimStream.innerHTML = "";
    return;
  }

  placeholder.style.display = "none";
  
  // Format into paragraphs if double-newlines exist
  const paragraphs = fullDocumentText.split("\n\n");
  finalParagraphs.innerHTML = "";

  paragraphs.forEach((pText, idx) => {
    if (!pText.trim() && idx < paragraphs.length - 1) return;
    const p = document.createElement("p");
    p.className = "flowing-paragraph";
    p.textContent = pText;
    finalParagraphs.appendChild(p);
  });

  if (currentInterimText) {
    interimStream.innerHTML = `<span class="interim-text-glow"> ${currentInterimText}</span>`;
  } else {
    interimStream.innerHTML = "";
  }

  dictationPad.scrollTop = dictationPad.scrollHeight;

  // Update live word count
  const allWords = (fullDocumentText + " " + currentInterimText).trim().split(/\s+/).filter(Boolean).length;
  hudWords.textContent = allWords;
  updateTelemetry(allWords);
}

// WebSocket Setup
function initWebSocket() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}/ws/stream`;

  ws = new WebSocket(wsUrl);
  ws.binaryType = "arraybuffer";

  ws.onopen = () => {
    console.log("[WS] Connected to Wispr Flow Engine");
    connectionStatus.innerHTML = `<span class="dot"></span><span class="status-label">Metal GPU Ready</span>`;
    connectionStatus.className = "status-indicator ready";
    sendConfig();
  };

  ws.onclose = () => {
    connectionStatus.innerHTML = `<span class="dot" style="background:#f43f5e"></span><span class="status-label">Reconnecting...</span>`;
    connectionStatus.className = "status-indicator";
    setTimeout(initWebSocket, 2000);
  };

  ws.onerror = (err) => {
    console.error("[WS] Error:", err);
  };

  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      handleServerMessage(data);
    } catch (e) {
      console.error("[WS] Non-JSON message:", event.data);
    }
  };
}

function sendConfig() {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      type: "config",
      task: currentTask,
      language: currentLanguage,
      style: currentStyle,
      custom_words: customWords,
      auto_paste: autoPaste,
      vad_threshold: vadThreshold,
      min_silence_ms: minSilenceMs
    }));
  }
}

// Resampling to 16000Hz Float32
function downsampleTo16k(inputBuffer, inputSampleRate) {
  if (inputSampleRate === 16000) {
    return new Float32Array(inputBuffer);
  }
  const ratio = inputSampleRate / 16000;
  const outLength = Math.floor(inputBuffer.length / ratio);
  const result = new Float32Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const srcIdx = i * ratio;
    const i0 = Math.floor(srcIdx);
    const i1 = Math.min(i0 + 1, inputBuffer.length - 1);
    const frac = srcIdx - i0;
    const s0 = inputBuffer[i0] || 0;
    const s1 = inputBuffer[i1] || 0;
    result[i] = s0 * (1 - frac) + s1 * frac;
  }
  return result;
}

// Handle Server Messages
function handleServerMessage(msg) {
  if (msg.type === "vad") {
    const percent = Math.round(msg.prob * 100);
    vadFill.style.width = `${percent}%`;
    vadVal.textContent = `${percent}%`;

    if (msg.prob >= vadThreshold) {
      flowPill.classList.add("active-speaking");
    } else {
      flowPill.classList.remove("active-speaking");
    }
  } else if (msg.type === "speech_start") {
    pillStateText.textContent = "Listening • Voice active...";
  } else if (msg.type === "interim") {
    const interim = msg.text ? msg.text.trim() : "";
    if (interim) {
      currentInterimText = interim;
      if (msg.latency_ms) hudLatency.textContent = `${msg.latency_ms} ms`;
      renderDocument();
    }
  } else if (msg.type === "final") {
    currentInterimText = "";
    const text = msg.text ? msg.text.trim() : "";
    
    if (text) {
      // Voice command: "scratch that" / "delete that"
      if (text.toLowerCase().includes("scratch that") || text.toLowerCase().includes("delete that")) {
        const sentences = fullDocumentText.split(/(?<=[.?!])\s+/);
        if (sentences.length > 1) {
          sentences.pop();
          fullDocumentText = sentences.join(" ");
        } else {
          fullDocumentText = "";
        }
        showToast("Deleted previous sentence");
        renderDocument();
        return;
      }

      // Continuous document flow (Exact Wispr Flow UX)
      if (fullDocumentText.length > 0) {
        if (!fullDocumentText.endsWith(" ") && !fullDocumentText.endsWith("\n")) {
          fullDocumentText += " ";
        }
      }
      fullDocumentText += text;
      
      renderDocument();

      if (msg.latency_ms) hudLatency.textContent = `${msg.latency_ms} ms`;
      if (msg.duration_sec) hudDuration.textContent = `${msg.duration_sec}s`;
      
      if (msg.auto_paste && msg.auto_paste.success) {
        showToast(`Typed into ${msg.auto_paste.app}!`);
      }
    }
  }
}

// Audio Recording Setup
async function startRecording() {
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true
      }
    });

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    try {
      audioContext = new AudioCtx({ sampleRate: 16000 });
    } catch (e) {
      audioContext = new AudioCtx();
    }
    
    if (audioContext.state === "suspended") {
      await audioContext.resume();
    }

    const inputSampleRate = audioContext.sampleRate;
    const source = audioContext.createMediaStreamSource(mediaStream);
    analyser = audioContext.createAnalyser();
    analyser.fftSize = 256;
    source.connect(analyser);

    const silentGain = audioContext.createGain();
    silentGain.gain.value = 0;

    scriptProcessor = audioContext.createScriptProcessor(2048, 1, 1);
    source.connect(scriptProcessor);
    scriptProcessor.connect(silentGain);
    silentGain.connect(audioContext.destination);

    scriptProcessor.onaudioprocess = (e) => {
      if (!isRecording) return;
      const rawFloat32 = e.inputBuffer.getChannelData(0);
      const resampled16k = downsampleTo16k(rawFloat32, inputSampleRate);

      if (ws && ws.readyState === WebSocket.OPEN && resampled16k.length > 0) {
        ws.send(resampled16k);
      }
    };

    isRecording = true;
    recordingStartTime = Date.now();
    micBtn.classList.add("recording");
    pillStateText.textContent = "Listening • Real-time Wispr Flow active";

    clearInterval(durationInterval);
    durationInterval = setInterval(() => {
      if (isRecording && recordingStartTime > 0) {
        const secs = ((Date.now() - recordingStartTime) / 1000).toFixed(1);
        hudDuration.textContent = `${secs}s`;
      }
    }, 100);

    placeholder.style.display = "none";
    renderDocument();

    drawWaveform();
    showToast("Microphone active! Speak naturally.");
  } catch (err) {
    console.error("Microphone access error:", err);
    alert("Microphone error: " + err.message + "\nPlease allow microphone permissions in your browser.");
    stopRecording();
  }
}

function stopRecording() {
  isRecording = false;
  micBtn.classList.remove("recording");
  flowPill.classList.remove("active-speaking");
  pillStateText.textContent = "Paused • Click Mic to Resume";

  clearInterval(durationInterval);
  durationInterval = null;

  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "stop" }));
  }

  if (scriptProcessor) {
    scriptProcessor.disconnect();
    scriptProcessor = null;
  }
  if (mediaStream) {
    mediaStream.getTracks().forEach(t => t.stop());
    mediaStream = null;
  }
  if (audioContext && audioContext.state !== "closed") {
    audioContext.close();
    audioContext = null;
  }
  if (animationFrameId) {
    cancelAnimationFrame(animationFrameId);
  }
  clearCanvas();

  currentInterimText = "";
  renderDocument();
}

function toggleRecording() {
  if (isRecording) {
    stopRecording();
  } else {
    startRecording();
  }
}

// Waveform Visualizer
function drawWaveform() {
  if (!isRecording || !analyser) return;

  const bufferLength = analyser.frequencyBinCount;
  const dataArray = new Uint8Array(bufferLength);
  analyser.getByteFrequencyData(dataArray);

  canvasCtx.clearRect(0, 0, waveformCanvas.width, waveformCanvas.height);

  const barCount = 48;
  const barWidth = 3;
  const gap = 3;
  const startX = (waveformCanvas.width - (barCount * (barWidth + gap))) / 2;

  for (let i = 0; i < barCount; i++) {
    const val = dataArray[i * 2] || 0;
    const barHeight = Math.max(3, (val / 255) * (waveformCanvas.height - 4));
    const x = startX + i * (barWidth + gap);
    const y = (waveformCanvas.height - barHeight) / 2;

    const grad = canvasCtx.createLinearGradient(0, y, 0, y + barHeight);
    grad.addColorStop(0, "#a78bfa");
    grad.addColorStop(1, "#6366f1");

    canvasCtx.fillStyle = grad;
    canvasCtx.beginPath();
    canvasCtx.roundRect(x, y, barWidth, barHeight, 2);
    canvasCtx.fill();
  }

  animationFrameId = requestAnimationFrame(drawWaveform);
}

function clearCanvas() {
  canvasCtx.clearRect(0, 0, waveformCanvas.width, waveformCanvas.height);
}

function updateTelemetry(totalWords) {
  if (recordingStartTime > 0 && isRecording) {
    const elapsedMinutes = (Date.now() - recordingStartTime) / 60000;
    if (elapsedMinutes > 0.03) {
      const wpm = Math.round(totalWords / elapsedMinutes);
      hudWpm.textContent = `${wpm} WPM`;
    }
  }
}

// Style Tabs Switcher
styleTabs.forEach(tab => {
  tab.addEventListener("click", () => {
    styleTabs.forEach(t => t.classList.remove("active"));
    tab.classList.add("active");
    currentStyle = tab.dataset.style;
    localStorage.setItem("wispr_style", currentStyle);
    specModeDisplay.textContent = tab.textContent.trim();
    sendConfig();
    showToast(`Style: ${tab.textContent.trim()}`);
  });
});

// Auto-Paste Toggle
autoPasteToggle.addEventListener("change", (e) => {
  autoPaste = e.target.checked;
  localStorage.setItem("wispr_auto_paste", autoPaste);
  updateTargetAppBadge();
  sendConfig();
  showToast(autoPaste ? "Auto-Paste into Mac App Enabled" : "Auto-Paste Disabled");
});

// Custom Dictionary Tags
function renderTags() {
  tagsList.innerHTML = "";
  customWords.forEach((word, idx) => {
    const badge = document.createElement("span");
    badge.className = "tag-badge";
    badge.innerHTML = `${word} <span class="tag-remove">&times;</span>`;
    badge.querySelector(".tag-remove").onclick = () => {
      customWords.splice(idx, 1);
      saveCustomWords();
    };
    tagsList.appendChild(badge);
  });
}

function addCustomWord() {
  const val = dictInput.value.trim();
  if (val && !customWords.includes(val)) {
    customWords.push(val);
    saveCustomWords();
    dictInput.value = "";
  }
}

function saveCustomWords() {
  localStorage.setItem("wispr_custom_words", JSON.stringify(customWords));
  renderTags();
  sendConfig();
}

addWordBtn.addEventListener("click", addCustomWord);
dictInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    addCustomWord();
  }
});

// Sliders
vadSlider.addEventListener("input", (e) => {
  vadThreshold = parseFloat(e.target.value);
  vadSliderVal.textContent = vadThreshold.toFixed(2);
});

silenceSlider.addEventListener("input", (e) => {
  minSilenceMs = parseInt(e.target.value);
  silenceSliderVal.textContent = `${minSilenceMs} ms`;
});

saveSettingsBtn.addEventListener("click", () => {
  localStorage.setItem("wispr_vad_threshold", vadThreshold);
  localStorage.setItem("wispr_min_silence", minSilenceMs);
  sendConfig();
  settingsModal.classList.remove("open");
  showToast("Settings applied!");
});

// Modals
openSettingsBtn.addEventListener("click", () => settingsModal.classList.add("open"));
closeSettingsBtn.addEventListener("click", () => settingsModal.classList.remove("open"));

openCommandsBtn.addEventListener("click", () => commandsModal.classList.add("open"));
closeCommandsBtn.addEventListener("click", () => commandsModal.classList.remove("open"));

[settingsModal, commandsModal].forEach(m => {
  m.addEventListener("click", (e) => {
    if (e.target === m) m.classList.remove("open");
  });
});

// Modes & Languages
modeTranscribe.addEventListener("click", () => {
  modeTranscribe.classList.add("active");
  modeTranslate.classList.remove("active");
  currentTask = "transcribe";
  sendConfig();
  showToast("Mode: Transcribe");
});

modeTranslate.addEventListener("click", () => {
  modeTranslate.classList.add("active");
  modeTranscribe.classList.remove("active");
  currentTask = "translate";
  sendConfig();
  showToast("Mode: Translate to English");
});

langSelect.addEventListener("change", (e) => {
  currentLanguage = e.target.value;
  sendConfig();
  showToast(`Language set: ${e.target.options[e.target.selectedIndex].text}`);
});

// Action Buttons
copyBtn.addEventListener("click", () => {
  if (!fullDocumentText) {
    showToast("No transcription to copy!");
    return;
  }
  navigator.clipboard.writeText(fullDocumentText).then(() => {
    showToast("Copied continuous document to clipboard!");
  });
});

clearBtn.addEventListener("click", () => {
  fullDocumentText = "";
  currentInterimText = "";
  renderDocument();
  hudWords.textContent = "0";
  hudWpm.textContent = "0 WPM";
  hudLatency.textContent = "0 ms";
  hudDuration.textContent = "0.0s";
  showToast("Cleared document");
});

downloadBtn.addEventListener("click", () => {
  if (!fullDocumentText) {
    showToast("Nothing to export!");
    return;
  }
  const blob = new Blob([fullDocumentText], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `wispr_flow_${Date.now()}.txt`;
  a.click();
  URL.revokeObjectURL(url);
  showToast("Exported document as .txt");
});

function showToast(msg) {
  toast.textContent = msg;
  toast.classList.add("show");
  setTimeout(() => {
    toast.classList.remove("show");
  }, 2200);
}

// File drop
dropZone.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.style.borderColor = "#8b5cf6";
});
dropZone.addEventListener("dragleave", () => {
  dropZone.style.borderColor = "var(--border-color)";
});
dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.style.borderColor = "var(--border-color)";
  if (e.dataTransfer.files && e.dataTransfer.files[0]) {
    uploadAudioFile(e.dataTransfer.files[0]);
  }
});

fileInput.addEventListener("change", (e) => {
  if (e.target.files && e.target.files[0]) {
    uploadAudioFile(e.target.files[0]);
  }
});

async function uploadAudioFile(file) {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("task", currentTask);
  formData.append("language", currentLanguage);
  formData.append("style", currentStyle);
  formData.append("custom_words", customWords.join(","));

  pillStateText.textContent = `Transcribing file: ${file.name}...`;
  showToast(`Uploading ${file.name}...`);

  try {
    const res = await fetch("/api/transcribe_file", {
      method: "POST",
      body: formData
    });
    const data = await res.json();
    if (data.error) {
      alert("Transcription error: " + data.error);
    } else {
      if (fullDocumentText.length > 0) fullDocumentText += "\n\n";
      fullDocumentText += data.text;
      renderDocument();

      hudLatency.textContent = `${data.latency_ms} ms`;
      hudDuration.textContent = `${data.duration_sec}s`;
      showToast(`Transcription finished in ${data.latency_ms}ms!`);
    }
  } catch (err) {
    console.error("Upload error:", err);
    alert("Upload failed: " + err.message);
  } finally {
    pillStateText.textContent = "Ready • Click Mic to Speak";
  }
}

// Keyboard Shortcut: Space to dictate
window.addEventListener("keydown", (e) => {
  if (e.code === "Space" && e.target === document.body) {
    e.preventDefault();
    toggleRecording();
  }
});

micBtn.addEventListener("click", toggleRecording);

// Connect on load
initWebSocket();
