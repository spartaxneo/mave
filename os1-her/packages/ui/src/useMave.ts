import { useCallback, useEffect, useRef, useState } from "react";
import {
  ConnectionState,
  type Participant,
  type RemoteParticipant,
  type RemoteTrack,
  Room,
  RoomEvent,
  Track,
} from "livekit-client";
import { sound } from "./sound";
import type {
  ActiveSurface,
  AgentState,
  ConnectorPolicy,
  MemoryCategory,
  MaveBusState,
  MaveConfig,
  MaveState,
  Phase,
  WorkItem,
} from "./types";

export type { AgentState, MaveBusState, MaveConfig, MaveState, Phase, WorkItem };

const INITIAL: MaveState = {
  connection: "idle",
  phase: "preflight",
  agentState: "initializing",
  chips: [],
  work: [],
  voice: "voice_1_warm",
  voiceGender: "female",
  personaGender: "female",
  agentName: "MAVE",
  agentLine: "",
  userLine: "",
  micActive: false,
  installerStatus: "checking",
  installerPercent: 0,
  installerReady: false,
};

export const INITIAL_BUS: MaveBusState = {
  connected: false,
  activeSurface: "conversation",
  mood: { warmth: 0.45, pace: 0.45, overwhelm: 0.15, compactMode: false },
  runs: [],
  canvas: null,
  pendingAction: null,
  undoToast: null,
  rememberedShimmer: null,
  memories: [],
  connectors: [],
  inbox: [],
  profile: { name: "", agentName: "MAVE", personaGender: "female", voiceGender: "female" },
  voice: { voiceKey: "voice_1_warm", voiceGender: "female", personaGender: "female", speed: 0.96, temperature: 0.72, styleNote: "" },
  cua: {
    connected: false,
    status: "disconnected",
    manifest: {
      version: "3",
      mode: "bounded",
      allowedApps: ["Finder", "Notes", "Calendar", "Safari", "Google Chrome", "Preview", "Music"],
      allowedPaths: ["~/Desktop", "~/Documents", "~/Downloads"],
      blockedApps: ["Terminal", "iTerm", "Keychain Access", "System Settings", "1Password", "Bitwarden"],
      telemetryEnabled: false,
    },
    recentActivity: [],
  },
  herComputer: { online: true, resolution: "1920x1080", recentActivity: [] },
  visiblePhrases: [],
  guardianAlert: null,
};

function parseJson<T>(raw: string | undefined, fallback: T): T {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

const MAVE_VOICE_STORAGE_KEY = "mave.voice_name";
const SAMANTHA_VOICE_STORAGE_KEY = MAVE_VOICE_STORAGE_KEY;
const OPERATOR_VOICE_STORAGE_KEY = "mave.operator_voice_name";

let activeSpeechInterval: number | null = null;
let activeResumeInterval: number | null = null;
let activeSafetyTimeout: number | null = null;
let lockedMaveFemaleVoice: SpeechSynthesisVoice | null = null;
let lockedMaveMaleVoice: SpeechSynthesisVoice | null = null;
let lockedOperatorVoice: SpeechSynthesisVoice | null = null;

let activeMaveVoiceGender: "male" | "female" = "female";
let activeMaveVoiceKey = "voice_1_warm";
let activeMaveVoiceSpeed = 0.96;

let activeNeuralSource: AudioBufferSourceNode | null = null;
let activeAudioElement: HTMLAudioElement | null = null;
let activeAudioObjectUrl: string | null = null;
let sharedPlaybackAudioCtx: AudioContext | null = null;
let sharedMicAudioCtx: AudioContext | null = null;
let activeUtteranceRef: SpeechSynthesisUtterance | null = null;
let activeScriptProcessorKeepAlive: AudioNode | null = null;
let activeNeuralAnimId: number | null = null;
let lastAgentSpeechStartTime = 0;
let lastAgentSpeechEndTime = 0;
let lastSayTriggerTime = 0;
let isSayInFlight = false;
let lastDispatchedPhrase = "";
let lastDispatchedPhraseTime = 0;
let isAgentSpeakingGlobally = false;
let agentSpeechCooldownTimer: number | null = null;
let currentSpeechEpoch = 0;
let activeSpeechAbortCtrl: AbortController | null = null;
let lastAgentUtteredText = "";
let lastUserVocalEnergyTime = 0;
let recGlobalRef: any = null;
let isRecRunningGlobal = false;
let activeOrchestratorUrl = "http://127.0.0.1:9000";
let activeClientToken: string | undefined = undefined;

function getAuthHeaders(extra?: Record<string, string>): Record<string, string> {
  return {
    "Content-Type": "application/json",
    ...(activeClientToken ? { Authorization: `Bearer ${activeClientToken}` } : {}),
    ...(extra ?? {}),
  };
}

function getSharedPlaybackAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const AudioContextClass = window.AudioContext || (window as any).webkitAudioContext;
  if (!AudioContextClass) return null;
  if (!sharedPlaybackAudioCtx || sharedPlaybackAudioCtx.state === "closed") {
    sharedPlaybackAudioCtx = new AudioContextClass();
  }
  return sharedPlaybackAudioCtx;
}

function getSharedMicAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const AudioContextClass = window.AudioContext || (window as any).webkitAudioContext;
  if (!AudioContextClass) return null;
  if (!sharedMicAudioCtx || sharedMicAudioCtx.state === "closed") {
    sharedMicAudioCtx = new AudioContextClass();
  }
  return sharedMicAudioCtx;
}

function primeAudioContextSync(ctx: AudioContext | null): void {
  if (!ctx || (ctx.state as string) === "running") return;
  try {
    void ctx.resume().catch(() => {});
    const buf = ctx.createBuffer(1, 1, ctx.sampleRate || 22050);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    src.start(0);
  } catch {}
}

/** Synchronously create and unlock WebAudio inside user gesture handlers ("Begin", taps, keydown). */
export function unlockAudioEngineSync(): AudioContext | null {
  const ctx = getSharedPlaybackAudioContext();
  primeAudioContextSync(ctx);
  const micCtx = getSharedMicAudioContext();
  primeAudioContextSync(micCtx);
  return ctx;
}

if (typeof window !== "undefined") {
  const unlockPlaybackCtx = () => {
    void unlockAudioEngineSync();
  };
  window.addEventListener("pointerdown", unlockPlaybackCtx, { passive: true });
  window.addEventListener("keydown", unlockPlaybackCtx, { passive: true });
}

function clearActiveAudioElement() {
  if (activeAudioElement) {
    try {
      activeAudioElement.onplay = null;
      activeAudioElement.onended = null;
      activeAudioElement.onerror = null;
      activeAudioElement.ontimeupdate = null;
      activeAudioElement.pause();
      activeAudioElement.removeAttribute("src");
      activeAudioElement.load();
    } catch {}
    activeAudioElement = null;
  }
  if (activeAudioObjectUrl) {
    try {
      URL.revokeObjectURL(activeAudioObjectUrl);
    } catch {}
    activeAudioObjectUrl = null;
  }
}

function clearActiveSpeechResources(abortInFlightFetch = true) {
  lastAgentSpeechEndTime = Date.now();
  isAgentSpeakingGlobally = false;
  if (abortInFlightFetch && activeSpeechAbortCtrl) {
    try {
      activeSpeechAbortCtrl.abort();
    } catch {}
    activeSpeechAbortCtrl = null;
  }
  if (agentSpeechCooldownTimer !== null) {
    window.clearTimeout(agentSpeechCooldownTimer);
    agentSpeechCooldownTimer = null;
  }
  if (activeNeuralAnimId !== null) {
    cancelAnimationFrame(activeNeuralAnimId);
    activeNeuralAnimId = null;
  }
  if (activeNeuralSource) {
    try {
      activeNeuralSource.onended = null;
      activeNeuralSource.stop();
      activeNeuralSource.disconnect();
    } catch {}
    activeNeuralSource = null;
  }
  clearActiveAudioElement();
  if (activeSpeechInterval !== null) {
    window.clearInterval(activeSpeechInterval);
    activeSpeechInterval = null;
  }
  if (activeResumeInterval !== null) {
    window.clearInterval(activeResumeInterval);
    activeResumeInterval = null;
  }
  if (activeSafetyTimeout !== null) {
    window.clearTimeout(activeSafetyTimeout);
    activeSafetyTimeout = null;
  }
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
    } catch {}
  }
}

export function stopCurrentSpeech() {
  currentSpeechEpoch += 1;
  clearActiveSpeechResources(true);
}

/** Normalize common phonetic STT errors and misrecognized proper nouns. */
export function normalizeSpokenTerms(text: string): string {
  let t = text;
  const replacements: [RegExp, string][] = [
    [/\b(instaggaal|insta\s*gaal|insta\s*gal|insta\s*gram)\b/gi, "Instagram"],
    [/\b(samatha|samanta)\b/gi, "Mave"],
    [/\bwhat\s+do\s+about\b/gi, "what to do about"],
    [/\bwhats\s*app\b/gi, "WhatsApp"],
    [/\byou\s*tube\b/gi, "YouTube"],
    [/\btik\s*tok\b/gi, "TikTok"],
    [/\bchat\s*gpt\b/gi, "ChatGPT"],
    [/\bmac\s*book\b/gi, "MacBook"],
    [/\bos\s*one\b/gi, "Mave"],
    [/\bos\s*1\b/gi, "Mave"],
  ];
  for (const [rx, rep] of replacements) {
    t = t.replace(rx, rep);
  }
  return t;
}

/** Check if heard transcription is acoustic speaker feedback or silence hallucination. */
export function isEchoOrSilenceHallucination(
  transcript: string,
  lastAgentLine: string,
  _lastVocalEnergyTime: number,
  _now: number,
): boolean {
  const clean = transcript.toLowerCase().replace(/[^a-z0-9\s]/g, "").trim();
  if (!clean || clean.length < 2) return true;

  // Reject true silence / decoder hallucination phrases emitted by models on silence
  const trueSilenceHallucinations = new Set([
    "subtitles by",
    "subtitles",
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "like and subscribe",
    "subscribe to our channel",
    "amara.org",
    "translated by",
    "captioned by",
  ]);
  if (trueSilenceHallucinations.has(clean)) {
    return true;
  }

  // Acoustic echo rejection: ONLY reject if the transcription is a verbatim recapture of the ENTIRE long prompt sentence (> 30 chars).
  // NEVER reject short answers or prompt option choices (e.g. 'female', 'male', 'with people', 'good', 'complicated').
  if (lastAgentLine) {
    const cleanAgent = lastAgentLine.toLowerCase().replace(/[^a-z0-9\s]/g, "").trim();
    if (cleanAgent.length > 30 && clean.length > 25 && (clean === cleanAgent || clean.startsWith(cleanAgent))) {
      return true;
    }
  }

  return false;
}

export function ensureVoicesLoaded(): Promise<SpeechSynthesisVoice[]> {
  return new Promise((resolve) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      resolve([]);
      return;
    }
    const current = window.speechSynthesis.getVoices();
    if (current && current.length > 0) {
      resolve(current);
      return;
    }
    let resolved = false;
    const onVoices = () => {
      if (resolved) return;
      resolved = true;
      window.speechSynthesis.removeEventListener("voiceschanged", onVoices);
      resolve(window.speechSynthesis.getVoices());
    };
    window.speechSynthesis.addEventListener("voiceschanged", onVoices);
    window.setTimeout(onVoices, 800);
  });
}

const NOVELTY_OR_ROBOTIC_VOICE_RE =
  /\b(eddy|reed|rocko|flo|shelley|grandma|grandpa|sandy|albert|fred|junior|kathy|princess|ralph|trinoids|bubbles|cellos|bad|bells|organ|whisper|zarvox|boing|deranged|hysterical|daniel|good\s*news)\b/i;

/** Resolves the calm, measured natural Male Operator voice for setup & onboarding. */
export function resolveOperatorVoice(): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  if (lockedOperatorVoice) return lockedOperatorVoice;

  const voices = window.speechSynthesis.getVoices();
  if (!voices || voices.length === 0) return null;

  try {
    const savedName = localStorage.getItem(OPERATOR_VOICE_STORAGE_KEY);
    if (savedName) {
      if (NOVELTY_OR_ROBOTIC_VOICE_RE.test(savedName)) {
        localStorage.removeItem(OPERATOR_VOICE_STORAGE_KEY);
      } else {
        const match = voices.find((v) => v.name === savedName);
        if (match) {
          lockedOperatorVoice = match;
          return match;
        }
      }
    }
  } catch {}

  // 1. High-fidelity natural conversational male voices (Neural/Enhanced macOS & Google)
  const naturalMale = voices.find(
    (v) =>
      v.lang.startsWith("en") &&
      !NOVELTY_OR_ROBOTIC_VOICE_RE.test(v.name) &&
      (v.name.includes("Andrew") ||
        v.name.includes("Brian") ||
        v.name.includes("Aaron") ||
        v.name.includes("Evan") ||
        v.name.includes("Nathan") ||
        v.name.includes("Alex") ||
        v.name.includes("Oliver") ||
        v.name.includes("Siri") ||
        v.name.includes("Aman") ||
        v.name.includes("Rishi") ||
        v.name.includes("Google US English Male") ||
        v.name.includes("Google UK English Male") ||
        v.name.includes("Guy") ||
        v.name.includes("Arthur")) &&
      !v.name.toLowerCase().includes("female") &&
      !v.name.toLowerCase().includes("samantha"),
  );

  if (naturalMale) {
    lockedOperatorVoice = naturalMale;
    try { localStorage.setItem(OPERATOR_VOICE_STORAGE_KEY, naturalMale.name); } catch {}
    return naturalMale;
  }

  // 2. High-quality natural English male voices
  const maleVoices = voices.find(
    (v) =>
      v.lang.startsWith("en") &&
      !NOVELTY_OR_ROBOTIC_VOICE_RE.test(v.name) &&
      (v.name.includes("George") ||
        v.name.includes("Ryan") ||
        v.name.toLowerCase().includes("male")) &&
      !v.name.toLowerCase().includes("female") &&
      !v.name.toLowerCase().includes("samantha"),
  );

  if (maleVoices) {
    lockedOperatorVoice = maleVoices;
    try { localStorage.setItem(OPERATOR_VOICE_STORAGE_KEY, maleVoices.name); } catch {}
    return maleVoices;
  }

  // 3. Fallback: Any english non-female non-novelty voice
  const fallback = voices.find(
    (v) =>
      v.lang.startsWith("en") &&
      !NOVELTY_OR_ROBOTIC_VOICE_RE.test(v.name) &&
      !v.name.toLowerCase().includes("female") &&
      !v.name.toLowerCase().includes("samantha") &&
      !v.name.toLowerCase().includes("ava") &&
      !v.name.toLowerCase().includes("zoe") &&
      !v.name.toLowerCase().includes("victoria"),
  );

  const chosen = fallback || voices.find((v) => v.default && !NOVELTY_OR_ROBOTIC_VOICE_RE.test(v.name)) || voices[0];
  if (chosen) {
    lockedOperatorVoice = chosen;
    return chosen;
  }
  return null;
}

/** Resolves Mave's natural voice honoring selected gender ("female" or "male"). */
export function resolveMaveVoice(gender: "male" | "female" = activeMaveVoiceGender): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  if (gender === "male") {
    if (lockedMaveMaleVoice) return lockedMaveMaleVoice;
    const op = resolveOperatorVoice();
    if (op) lockedMaveMaleVoice = op;
    return op;
  }
  if (lockedMaveFemaleVoice) return lockedMaveFemaleVoice;

  const voices = window.speechSynthesis.getVoices();
  if (!voices || voices.length === 0) return null;

  try {
    const savedName = localStorage.getItem(MAVE_VOICE_STORAGE_KEY);
    if (savedName) {
      if (NOVELTY_OR_ROBOTIC_VOICE_RE.test(savedName) || savedName.toLowerCase().includes("ryan")) {
        localStorage.removeItem(MAVE_VOICE_STORAGE_KEY);
      } else {
        const match = voices.find((v) => v.name === savedName);
        if (match) {
          lockedMaveFemaleVoice = match;
          return match;
        }
      }
    }
  } catch {}

  // 1. Prioritize native warm female voices (e.g. Samantha/Ava on macOS)
  const sam = voices.find((v) => v.name.toLowerCase().includes("samantha"));
  if (sam) {
    lockedMaveFemaleVoice = sam;
    try { localStorage.setItem(MAVE_VOICE_STORAGE_KEY, sam.name); } catch {}
    return sam;
  }

  // 2. High-quality natural English female voices
  const naturalFemale = voices.find(
    (v) =>
      v.lang.startsWith("en") &&
      !NOVELTY_OR_ROBOTIC_VOICE_RE.test(v.name) &&
      (v.name.includes("Ava") ||
        v.name.includes("Zoe") ||
        v.name.includes("Nicky") ||
        v.name.includes("Allison") ||
        v.name.includes("Victoria") ||
        v.name.includes("Karen") ||
        v.name.includes("Serena") ||
        v.name.includes("Google US English") ||
        v.name.toLowerCase().includes("female")) &&
      !v.name.toLowerCase().includes("male") &&
      !v.name.includes("Alex"),
  );

  const chosen = naturalFemale || voices.find((v) => v.default) || voices[0];
  if (chosen) {
    lockedMaveFemaleVoice = chosen;
    try { localStorage.setItem(MAVE_VOICE_STORAGE_KEY, chosen.name); } catch {}
    return chosen;
  }
  return null;
}

export const resolveHelloVoice = resolveMaveVoice;

if (typeof window !== "undefined" && "speechSynthesis" in window) {
  window.speechSynthesis.onvoiceschanged = () => {
    resolveOperatorVoice();
    resolveMaveVoice("female");
    resolveMaveVoice("male");
  };
  resolveOperatorVoice();
  resolveMaveVoice("female");
}

/** Unified Speech Synthesis engine with Chromium watchdog and hard safety fallback. */
function speakTextWithVoice(
  voice: SpeechSynthesisVoice | null,
  text: string,
  onEnd?: () => void,
  onLevel?: (lvl: number) => void,
  rate = 0.96,
  pitch = 1.0,
  onStart?: () => void,
  expectedEpoch?: number,
  onProgress?: (progress: number, durationMs: number) => void,
) {
  if (typeof window === "undefined" || !window.speechSynthesis) {
    onEnd?.();
    return;
  }

  const myEpoch = expectedEpoch ?? ++currentSpeechEpoch;
  if (myEpoch !== currentSpeechEpoch) return;
  const wasSpeakingOrPending = window.speechSynthesis.speaking || window.speechSynthesis.pending;
  clearActiveSpeechResources(true);
  sound.fadeOutWake(0.45);

  const cleanText = text
    .replace(/\[[^\]]+\]/g, "")
    .replace(/<[^>]+>/g, "")
    .replace(/\bMAVE(?:\s*1\.0)?\b/gi, "Mave")
    .replace(/\bOS[- ]?1\b/g, "O S 1")
    .trim();
  if (!cleanText) {
    onEnd?.();
    return;
  }

  // Mute microphone & pause speech recognition while assistant speaks
  isAgentSpeakingGlobally = true;
  lastAgentSpeechStartTime = Date.now();
  lastAgentUtteredText = cleanText;
  if (recGlobalRef && isRecRunningGlobal) {
    try {
      recGlobalRef.abort();
    } catch {}
    isRecRunningGlobal = false;
  }

  let finished = false;
  const startedAt = Date.now();
  const words = cleanText.split(/\s+/).length;
  const estDurationMs = Math.max(1200, (words * 400) / Math.max(0.7, rate));

  const finish = () => {
    lastAgentSpeechEndTime = Date.now();
    if (finished) return;
    finished = true;
    activeUtteranceRef = null;
    if (activeSpeechInterval !== null) {
      window.clearInterval(activeSpeechInterval);
      activeSpeechInterval = null;
    }
    if (activeResumeInterval !== null) {
      window.clearInterval(activeResumeInterval);
      activeResumeInterval = null;
    }
    if (activeSafetyTimeout !== null) {
      window.clearTimeout(activeSafetyTimeout);
      activeSafetyTimeout = null;
    }
    onProgress?.(1, estDurationMs);
    onLevel?.(0);

    // Acoustic guard cooldown: 280ms after speech ends to prevent self-echo
    if (agentSpeechCooldownTimer !== null) window.clearTimeout(agentSpeechCooldownTimer);
    agentSpeechCooldownTimer = window.setTimeout(() => {
      isAgentSpeakingGlobally = false;
      agentSpeechCooldownTimer = null;
      if (myEpoch === currentSpeechEpoch) {
        onEnd?.();
      }
      if (recGlobalRef && !isRecRunningGlobal) {
        try {
          recGlobalRef.start();
          isRecRunningGlobal = true;
        } catch {}
      }
    }, 280);
  };

  try {
    const utt = new SpeechSynthesisUtterance(cleanText);
    activeUtteranceRef = utt; // Prevent Chromium GC from silently dropping onend
    if (voice) {
      utt.voice = voice;
    }
    utt.rate = rate;
    utt.pitch = pitch;

    let hasStarted = false;
    let notSpeakingPolls = 0;
    let startTimeMs = startedAt;
    utt.onstart = () => {
      hasStarted = true;
      startTimeMs = Date.now();
      lastAgentSpeechStartTime = startTimeMs;
      onStart?.();
    };
    utt.onend = finish;
    utt.onerror = finish;

    // Chromium watchdog: keepalive resume every 1000ms
    activeResumeInterval = window.setInterval(() => {
      try {
        if (window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }
      } catch {}
    }, 1000);

    // Audio level simulation + tolerant stuck-speech watchdog (ignores brief inter-sentence pauses)
    activeSpeechInterval = window.setInterval(() => {
      const elapsed = Date.now() - startedAt;
      if (!window.speechSynthesis.speaking && !window.speechSynthesis.pending) {
        if (!hasStarted && elapsed > 4000) {
          finish();
          return;
        }
        if (hasStarted && Date.now() - startTimeMs > 600) {
          notSpeakingPolls += 1;
          if (notSpeakingPolls >= 14) {
            finish();
            return;
          }
        }
      } else {
        notSpeakingPolls = 0;
      }
      if (hasStarted) {
        const spokenElapsed = Date.now() - startTimeMs;
        onProgress?.(Math.min(0.98, spokenElapsed / estDurationMs), estDurationMs);
      }
      if (onLevel) {
        const t = Date.now() / 1000;
        const simulatedLevel = 0.35 + 0.25 * Math.sin(t * 11) + 0.15 * Math.cos(t * 19) + 0.08 * Math.random();
        onLevel(Math.min(1, Math.max(0.1, simulatedLevel)));
      }
    }, 50);

    // Safety timeout: generous bound (word count * 560ms + 3000ms)
    const maxDurationMs = Math.max(3000, words * 560 + 3000);
    activeSafetyTimeout = window.setTimeout(() => {
      if (!finished) {
        try {
          window.speechSynthesis.cancel();
        } catch {}
        finish();
      }
    }, maxDurationMs);

    const launchSpeak = () => {
      if (finished || myEpoch !== currentSpeechEpoch) return;
      try {
        window.speechSynthesis.speak(utt);
      } catch {
        finish();
      }
    };

    // Delay slightly after cancel() to avoid macOS Chromium synchronous cancel()+speak() deadlock
    if (wasSpeakingOrPending) {
      window.setTimeout(launchSpeak, 70);
    } else {
      launchSpeak();
    }
  } catch {
    finish();
  }
}

// Audio helper utilities for lossless in-browser WAV encoding
function encodeWavBlob(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeString = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };
  writeString(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeString(8, "WAVE");
  writeString(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeString(36, "data");
  view.setUint32(40, samples.length * 2, true);

  let offset = 44;
  for (let i = 0; i < samples.length; i++, offset += 2) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function downsampleTo16k(buffer: Float32Array, inputSampleRate: number): Float32Array {
  if (inputSampleRate === 16000) return buffer;
  const ratio = inputSampleRate / 16000;
  const newLength = Math.round(buffer.length / ratio);
  const result = new Float32Array(newLength);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < result.length) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
      accum += buffer[i];
      count++;
    }
    result[offsetResult] = count > 0 ? accum / count : 0;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return result;
}

export function getActiveOrchestratorUrl(): string {
  if (typeof window !== "undefined" && window.location.origin && !window.location.origin.startsWith("file://")) {
    return window.location.origin;
  }
  return activeOrchestratorUrl;
}

const MIN_BOOT_DWELL_MS = 6000;
const DECODED_AUDIO_CACHE_MAX = 32;
const decodedAudioCache = new Map<string, AudioBuffer>();

function getCachedDecodedAudio(key: string): AudioBuffer | undefined {
  const hit = decodedAudioCache.get(key);
  if (hit) {
    decodedAudioCache.delete(key);
    decodedAudioCache.set(key, hit);
  }
  return hit;
}

function setCachedDecodedAudio(key: string, buf: AudioBuffer): void {
  if (decodedAudioCache.has(key)) decodedAudioCache.delete(key);
  decodedAudioCache.set(key, buf);
  if (decodedAudioCache.size > DECODED_AUDIO_CACHE_MAX) {
    const oldest = decodedAudioCache.keys().next().value;
    if (oldest !== undefined) decodedAudioCache.delete(oldest);
  }
}

function bytesToBase64(bytes: Uint8Array): string {
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

/** Mirror backend `split_speech_chunks` so streaming chunks hit prewarmed cache keys 1:1. */
export function splitSpeechChunks(text: string, firstChunkMaxChars = 85, chunkMaxChars = 160): string[] {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return [];
  if (clean.length <= firstChunkMaxChars) return [clean];

  const rawSentences = clean.match(/[^.!?]+[.!?]+(?:\s+|$)|[^.!?]+$/g);
  const sentences = (rawSentences || [clean]).map((s) => s.trim()).filter(Boolean);
  if (sentences.length <= 1) return [clean];

  const chunks: string[] = [];
  let current = sentences[0];
  let idx = 1;
  while (idx < lenLess(sentences) && current.length < 28 && current.length + 1 + sentences[idx].length <= firstChunkMaxChars) {
    current = `${current} ${sentences[idx]}`;
    idx += 1;
  }
  chunks.push(current);

  let rest = "";
  for (let i = idx; i < sentences.length; i++) {
    const s = sentences[i];
    if (!rest) {
      rest = s;
    } else if (rest.length + 1 + s.length <= chunkMaxChars) {
      rest = `${rest} ${s}`;
    } else {
      chunks.push(rest);
      rest = s;
    }
  }
  if (rest) chunks.push(rest);
  return chunks.length > 0 ? chunks : [clean];
}

function lenLess(arr: string[]): number {
  return arr.length;
}

type SynthesizedChunkPayload = {
  bytes: Uint8Array<ArrayBuffer>;
  mimeType: string;
  audioBuffer?: AudioBuffer | null;
};

/** Play expressive speech via CosyVoice 2 or pipelined neural TTS with AudioContext + HTMLAudioElement failover. */
export async function playNeuralSpeech(
  text: string,
  voiceGender: "male" | "female",
  onEnd?: () => void,
  onLevel?: (lvl: number) => void,
  onStart?: () => void,
  opts?: {
    voiceKey?: string;
    speed?: number;
    epoch?: number;
    onProgress?: (progress: number, durationMs: number) => void;
  },
): Promise<boolean> {
  const cleanText = text
    .replace(/\[[^\]]+\]/g, "")
    .replace(/<[^>]+>/g, "")
    .replace(/\bMAVE(?:\s*1\.0)?\b/gi, "Mave")
    .replace(/\bOS[- ]?1\b/g, "O S 1")
    .trim();
  if (!cleanText) {
    onEnd?.();
    return true;
  }

  const myEpoch = opts?.epoch ?? ++currentSpeechEpoch;
  clearActiveSpeechResources(true);
  sound.fadeOutWake(0.45);

  // Immediately claim speaking gate before async fetch so STT/VAD cannot barge in mid-synthesis
  isAgentSpeakingGlobally = true;
  lastAgentSpeechStartTime = Date.now();
  lastAgentUtteredText = cleanText;
  if (recGlobalRef && isRecRunningGlobal) {
    try {
      recGlobalRef.abort();
    } catch {}
    isRecRunningGlobal = false;
  }

  const abortCtrl = new AbortController();
  activeSpeechAbortCtrl = abortCtrl;
  const fetchTimer = window.setTimeout(() => abortCtrl.abort(), 16000);

  const finalizeUtterance = () => {
    lastAgentSpeechEndTime = Date.now();
    if (activeNeuralAnimId !== null) {
      cancelAnimationFrame(activeNeuralAnimId);
      activeNeuralAnimId = null;
    }
    onLevel?.(0);
    if (agentSpeechCooldownTimer !== null) window.clearTimeout(agentSpeechCooldownTimer);
    agentSpeechCooldownTimer = window.setTimeout(() => {
      isAgentSpeakingGlobally = false;
      agentSpeechCooldownTimer = null;
      if (myEpoch === currentSpeechEpoch) {
        onEnd?.();
      }
      if (recGlobalRef && !isRecRunningGlobal) {
        try {
          recGlobalRef.start();
          isRecRunningGlobal = true;
        } catch {}
      }
    }, 280);
  };

  try {
    const hasActingTags = /\[[^\]]+\]|<[^>]+>/.test(text);
    const ctx = getSharedPlaybackAudioContext();
    if (ctx && (ctx.state as string) !== "running") {
      try {
        await Promise.race([
          ctx.resume(),
          new Promise((resolve) => window.setTimeout(resolve, 450)),
        ]);
      } catch {}
    }
    if (myEpoch !== currentSpeechEpoch) return true;

    const decodeBytes = async (bytes: Uint8Array<ArrayBuffer>): Promise<AudioBuffer | null> => {
      if (!ctx || (ctx.state as string) !== "running") return null;
      try {
        return await ctx.decodeAudioData(bytes.buffer.slice(0));
      } catch {
        return null;
      }
    };

    const fetchChunk = async (chunkText: string, rawTagText?: string): Promise<SynthesizedChunkPayload | null> => {
      const cacheKey = `${opts?.voiceKey || ""}|${voiceGender}|${opts?.speed ?? ""}|${chunkText}`;
      const memHit = getCachedDecodedAudio(cacheKey);
      if (memHit) {
        return { bytes: new Uint8Array(0), mimeType: "audio/wav", audioBuffer: memHit };
      }

      let data: any = null;
      if (rawTagText && /\[[^\]]+\]|<[^>]+>/.test(rawTagText)) {
        try {
          const cosyRes = await fetch(`${getActiveOrchestratorUrl()}/mave/voice/synthesize`, {
            method: "POST",
            headers: getAuthHeaders(),
            body: JSON.stringify({ text: rawTagText, sample_rate: 24000 }),
            signal: abortCtrl.signal,
          });
          if (cosyRes.ok) {
            const cosyJson = await cosyRes.json();
            if (cosyJson.audio_base64 && cosyJson.byte_length > 500) {
              data = cosyJson;
            }
          }
        } catch {}
      }
      if (myEpoch !== currentSpeechEpoch) return null;

      if (!data) {
        const res = await fetch(`${getActiveOrchestratorUrl()}/mave/voice/synthesize-local`, {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            text: chunkText,
            voice_gender: voiceGender,
            voice_key: opts?.voiceKey,
            speed: opts?.speed,
          }),
          signal: abortCtrl.signal,
        });
        if (!res.ok || myEpoch !== currentSpeechEpoch) return null;
        data = await res.json();
      }
      if (!data?.audio_base64 || myEpoch !== currentSpeechEpoch) return null;

      const binary = atob(data.audio_base64);
      const bytes = new Uint8Array(new ArrayBuffer(binary.length));
      for (let i = 0; i < binary.length; i++) {
        bytes[i] = binary.charCodeAt(i);
      }
      const mimeType: string =
        typeof data.format === "string" && data.format.startsWith("audio/")
          ? data.format
          : bytes[0] === 0x52 && bytes[1] === 0x49
          ? "audio/wav"
          : "audio/mpeg";
      const audioBuffer = await decodeBytes(bytes);
      if (audioBuffer) {
        setCachedDecodedAudio(cacheKey, audioBuffer);
      }
      return { bytes, mimeType, audioBuffer };
    };

    const chunks = hasActingTags ? [cleanText] : splitSpeechChunks(cleanText);
    const chunkWeights = chunks.map((c) => Math.max(1, c.split(/\s+/).filter(Boolean).length));
    const totalWords = chunkWeights.reduce((acc, w) => acc + w, 0) || 1;
    const estTotalMs = Math.max(800, totalWords * 420);

    // Kick off all chunk fetches in parallel; wait only for Chunk 0 before speaking!
    const chunkPromises = chunks.map((chunk, idx) =>
      fetchChunk(chunk, idx === 0 && hasActingTags ? text : undefined),
    );

    const playSinglePayload = (
      payload: SynthesizedChunkPayload,
      chunkText: string,
      weightStart: number,
      weightEnd: number,
      isFirst: boolean,
    ): Promise<boolean> =>
      new Promise((resolve) => {
        if (myEpoch !== currentSpeechEpoch) {
          resolve(false);
          return;
        }

        // Path A: Low-latency WebAudio AudioBufferSourceNode + AnalyserNode
        if (ctx && (ctx.state as string) === "running" && payload.audioBuffer) {
          const audioBuffer = payload.audioBuffer;
          if (activeNeuralSource) {
            try {
              activeNeuralSource.onended = null;
              activeNeuralSource.stop();
              activeNeuralSource.disconnect();
            } catch {}
            activeNeuralSource = null;
          }
          clearActiveAudioElement();

          const source = ctx.createBufferSource();
          source.buffer = audioBuffer;
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 256;
          analyser.smoothingTimeConstant = 0.3;
          source.connect(analyser);
          analyser.connect(ctx.destination);
          activeNeuralSource = source;

          const durationMs = Math.max(180, Math.round(audioBuffer.duration * 1000));
          const dataArray = new Uint8Array(analyser.frequencyBinCount);
          const playbackStartCtxTime = ctx.currentTime;
          let settled = false;
          let safetyTimer: number | null = null;

          const doneChunk = () => {
            if (settled) return;
            settled = true;
            if (safetyTimer !== null) {
              window.clearTimeout(safetyTimer);
              safetyTimer = null;
            }
            if (activeNeuralAnimId !== null) {
              cancelAnimationFrame(activeNeuralAnimId);
              activeNeuralAnimId = null;
            }
            if (activeNeuralSource === source) activeNeuralSource = null;
            try {
              source.onended = null;
              source.disconnect();
              analyser.disconnect();
            } catch {}
            opts?.onProgress?.(weightEnd, estTotalMs);
            resolve(myEpoch === currentSpeechEpoch);
          };

          const trackLevel = () => {
            if (settled || activeNeuralSource !== source || myEpoch !== currentSpeechEpoch) return;
            analyser.getByteFrequencyData(dataArray);
            let sum = 0;
            for (let i = 0; i < dataArray.length; i++) sum += dataArray[i];
            const avg = sum / dataArray.length;
            onLevel?.(Math.min(1, avg / 75));
            const elapsedSec = Math.max(0, ctx.currentTime - playbackStartCtxTime);
            const localProg = Math.min(1, elapsedSec / Math.max(0.18, audioBuffer.duration));
            opts?.onProgress?.(weightStart + localProg * (weightEnd - weightStart), estTotalMs);
            activeNeuralAnimId = requestAnimationFrame(trackLevel);
          };

          source.onended = doneChunk;
          safetyTimer = window.setTimeout(doneChunk, durationMs + 700);

          isAgentSpeakingGlobally = true;
          if (isFirst) {
            lastAgentSpeechStartTime = Date.now();
            onStart?.();
          }
          source.start(0);
          opts?.onProgress?.(weightStart, estTotalMs);
          activeNeuralAnimId = requestAnimationFrame(trackLevel);
          return;
        }

        // Path B: HTMLAudioElement fallback
        if (payload.bytes.length === 0) {
          resolve(false);
          return;
        }
        try {
          clearActiveAudioElement();
          const blob = new Blob([payload.bytes], { type: payload.mimeType });
          const objUrl = URL.createObjectURL(blob);
          activeAudioObjectUrl = objUrl;
          const audio = new Audio(objUrl);
          activeAudioElement = audio;

          let settled = false;
          let startedPlaying = false;
          let safetyTimer: number | null = null;
          const words = chunkText.split(/\s+/).length;
          const estDurationMs = Math.max(900, words * 420);

          const doneHtml = (ok: boolean) => {
            if (settled) return;
            settled = true;
            if (safetyTimer !== null) {
              window.clearTimeout(safetyTimer);
              safetyTimer = null;
            }
            if (activeNeuralAnimId !== null) {
              cancelAnimationFrame(activeNeuralAnimId);
              activeNeuralAnimId = null;
            }
            clearActiveAudioElement();
            if (ok) opts?.onProgress?.(weightEnd, estTotalMs);
            resolve(ok && myEpoch === currentSpeechEpoch);
          };

          const trackHtml = () => {
            if (settled || activeAudioElement !== audio || myEpoch !== currentSpeechEpoch) return;
            const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : estDurationMs / 1000;
            const localProg = Math.min(1, audio.currentTime / Math.max(0.18, dur));
            opts?.onProgress?.(weightStart + localProg * (weightEnd - weightStart), estTotalMs);
            const t = Date.now() / 1000;
            onLevel?.(audio.paused ? 0 : Math.min(1, 0.36 + 0.24 * Math.sin(t * 10) + 0.14 * Math.cos(t * 17)));
            activeNeuralAnimId = requestAnimationFrame(trackHtml);
          };

          audio.onplay = () => {
            startedPlaying = true;
            if (isFirst) {
              lastAgentSpeechStartTime = Date.now();
              onStart?.();
            }
            activeNeuralAnimId = requestAnimationFrame(trackHtml);
          };
          audio.onended = () => doneHtml(true);
          audio.onerror = () => doneHtml(startedPlaying);
          safetyTimer = window.setTimeout(() => doneHtml(true), Math.max(3200, words * 560 + 2000));

          isAgentSpeakingGlobally = true;
          if (isFirst) lastAgentSpeechStartTime = Date.now();
          void audio.play().catch(() => doneHtml(false));
        } catch {
          resolve(false);
        }
      });

    let cumWords = 0;
    for (let i = 0; i < chunks.length; i++) {
      const payload = await chunkPromises[i];
      if (myEpoch !== currentSpeechEpoch) return true;
      if (!payload) {
        if (i === 0) {
          isAgentSpeakingGlobally = false;
          return false;
        }
        break;
      }
      const wStart = cumWords / totalWords;
      cumWords += chunkWeights[i];
      const wEnd = cumWords / totalWords;
      const ok = await playSinglePayload(payload, chunks[i], wStart, wEnd, i === 0);
      if (!ok) {
        if (myEpoch !== currentSpeechEpoch) return true;
        if (i === 0) {
          isAgentSpeakingGlobally = false;
          return false;
        }
        break;
      }
    }

    if (myEpoch === currentSpeechEpoch) {
      finalizeUtterance();
    }
    return true;
  } catch (err) {
    if (myEpoch !== currentSpeechEpoch) return true;
    console.warn("Neural speech error, falling back to Web Speech:", err);
    isAgentSpeakingGlobally = false;
    return false;
  } finally {
    if (activeSpeechAbortCtrl === abortCtrl) activeSpeechAbortCtrl = null;
    window.clearTimeout(fetchTimer);
  }
}

/** Speak onboarding/setup lines with warm conversational Operator voice (Edge Neural Andrew Multilingual / tuned local fallback). */
export function speakTextWithOperator(
  text: string,
  onEnd?: () => void,
  onLevel?: (lvl: number) => void,
  onStart?: () => void,
  onProgress?: (progress: number, durationMs: number) => void,
) {
  const myEpoch = ++currentSpeechEpoch;
  playNeuralSpeech(text, "male", onEnd, onLevel, onStart, { voiceKey: "operator_male", speed: 0.93, epoch: myEpoch, onProgress })
    .then((success) => {
      if (!success && myEpoch === currentSpeechEpoch) {
        speakTextWithVoice(resolveOperatorVoice(), text, onEnd, onLevel, 0.93, 0.94, onStart, myEpoch, onProgress);
      }
    })
    .catch(() => {
      if (myEpoch === currentSpeechEpoch) {
        speakTextWithVoice(resolveOperatorVoice(), text, onEnd, onLevel, 0.93, 0.94, onStart, myEpoch, onProgress);
      }
    });
}

/** Speak with Mave's calibrated voice honoring active gender ("female" or "male") and pace. */
export function speakTextWithMave(
  text: string,
  onEnd?: () => void,
  onLevel?: (lvl: number) => void,
  onStart?: () => void,
  overrideGender?: "male" | "female",
  onProgress?: (progress: number, durationMs: number) => void,
) {
  const myEpoch = ++currentSpeechEpoch;
  const gender = overrideGender ?? activeMaveVoiceGender;
  const speed = activeMaveVoiceSpeed;
  const voiceKey =
    gender === "male"
      ? "voice_male"
      : activeMaveVoiceKey === "voice_2_bright"
      ? "voice_2_bright"
      : "voice_1_warm";
  playNeuralSpeech(text, gender, onEnd, onLevel, onStart, { voiceKey, speed, epoch: myEpoch, onProgress })
    .then((success) => {
      if (!success && myEpoch === currentSpeechEpoch) {
        speakTextWithVoice(resolveMaveVoice(gender), text, onEnd, onLevel, speed, gender === "male" ? 0.96 : 1.0, onStart, myEpoch, onProgress);
      }
    })
    .catch(() => {
      if (myEpoch === currentSpeechEpoch) {
        speakTextWithVoice(resolveMaveVoice(gender), text, onEnd, onLevel, speed, gender === "male" ? 0.96 : 1.0, onStart, myEpoch, onProgress);
      }
    });
}

/** Capture real webcam frame on demand, immediately stopping tracks so the privacy indicator doesn't linger. */
export async function captureWebcamSnapshot(): Promise<string | null> {
  if (typeof window === "undefined" || !navigator.mediaDevices?.getUserMedia) return null;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 720 } },
    });
    const video = document.createElement("video");
    video.srcObject = stream;
    video.muted = true;
    await video.play();
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      stream.getTracks().forEach((t) => t.stop());
      return null;
    }
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
    stream.getTracks().forEach((t) => t.stop());
    return dataUrl;
  } catch (err) {
    console.warn("captureWebcamSnapshot failed:", err);
    return null;
  }
}

interface TokenResponse {
  engine: "drama3" | "live3" | "local";
  url: string;
  token: string;
  session_id?: string;
  brain_url?: string;
}

export function useMave(config: MaveConfig) {
  if (config?.orchestratorUrl) {
    activeOrchestratorUrl = config.orchestratorUrl;
  }
  activeClientToken = config?.clientToken;
  const [state, setState] = useState<MaveState>(INITIAL);
  const [bus, setBus] = useState<MaveBusState>(INITIAL_BUS);
  const room = useRef<Room | null>(null);
  const levels = useRef({ agent: 0, user: 0 });
  const engine = useRef<TokenResponse["engine"]>("drama3");
  const events = useRef<{ close: () => void } | null>(null);
  const switching = useRef(false);
  const connectRef = useRef<(name?: string, storageDir?: string) => Promise<void>>(async () => {});
  const sayRef = useRef<(phrase: string, source?: "tap" | "voice") => void | Promise<void>>(() => {});
  const lastCameraCaptureRef = useRef<number>(0);
  const recRef = useRef<any>(null);
  const isRecRunningRef = useRef<boolean>(false);
  const userNameRef = useRef<string>("Shivam");
  const transitionedToWelcomeRef = useRef<boolean>(false);
  const bootEnteredAtRef = useRef<number>(0);
  const bootTransitionTimerRef = useRef<number | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  const apiFetch = useCallback(
    async (path: string, init?: RequestInit) => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(config.clientToken ? { Authorization: `Bearer ${config.clientToken}` } : {}),
        ...((init?.headers as Record<string, string>) ?? {}),
      };
      const resp = await fetch(`${config.orchestratorUrl.replace(/\/$/, "")}${path}`, { ...init, headers });
      return resp;
    },
    [config.orchestratorUrl, config.clientToken],
  );

  // Subscribe to the orchestrator's realtime WS /mave/events state bus (works even with voice off).
  useEffect(() => {
    if (window.location.hash.includes("preview=")) return;
    let alive = true;
    let ws: WebSocket | null = null;
    let retryTimer = 0;

    const applySnapshot = (snap: Partial<MaveBusState>) => {
      if (snap.voice) {
        if (snap.voice.voiceKey) activeMaveVoiceKey = snap.voice.voiceKey;
        if (snap.voice.voiceGender) activeMaveVoiceGender = snap.voice.voiceGender;
        else if (snap.voice.voiceKey) {
          activeMaveVoiceGender = snap.voice.voiceKey.includes("male") && !snap.voice.voiceKey.includes("female") ? "male" : "female";
        }
        if (typeof snap.voice.speed === "number") activeMaveVoiceSpeed = snap.voice.speed;
      }
      if (snap.profile?.personaGender) {
        activeMaveVoiceGender = snap.profile.personaGender;
      }
      setBus((prev) => ({
        ...prev,
        ...snap,
        connected: true,
      }));
      if (snap.voice || snap.profile) {
        setState((s) => ({
          ...s,
          voice: snap.voice?.voiceKey ?? s.voice,
          voiceGender: snap.voice?.voiceGender ?? activeMaveVoiceGender,
          personaGender: snap.profile?.personaGender ?? snap.voice?.personaGender ?? activeMaveVoiceGender,
          agentName: snap.profile?.agentName ?? s.agentName,
        }));
      }
    };

    const loadHttp = async () => {
      try {
        const res = await apiFetch("/mave/state");
        if (res.ok && alive) applySnapshot((await res.json()) as Partial<MaveBusState>);
      } catch {
        /* orchestrator may be starting */
      }
    };

    const openWs = () => {
      if (!alive) return;
      const base = config.orchestratorUrl.replace(/\/$/, "").replace(/^http/, "ws");
      const tokenQ = config.clientToken ? `?token=${encodeURIComponent(config.clientToken)}` : "";
      try {
        ws = new WebSocket(`${base}/mave/events${tokenQ}`);
        ws.onmessage = (ev) => {
          try {
            const data = JSON.parse(String(ev.data)) as any;
            if (data.type === "snapshot") applySnapshot(data);
            else if (data.type === "guardian_alert") {
              setBus((prev) => ({ ...prev, guardianAlert: data }));
            } else if (data.type === "installer_progress") {
              if (data.error_type) {
                const errMsg = data.error_message || `Installation error: ${data.error_type}`;
                setState((s) => ({
                  ...s,
                  error: errMsg,
                  installerStatus: "error",
                  installerMessage: errMsg,
                  installerReady: false,
                }));
              } else {
                setState((s) => ({
                  ...s,
                  error: undefined,
                  installerStatus: data.status,
                  installerPercent: data.percent,
                  installerComponent: data.component,
                  installerComponentLabel: data.component_label,
                  installerMessage: data.message,
                  installerReady: data.status === "ready" || (data.percent != null && data.percent >= 100),
                  installerEtaSeconds: typeof data.eta_seconds === "number" ? data.eta_seconds : undefined,
                }));
              }
            } else if (data.type === "open_url" && typeof data.url === "string" && data.url.startsWith("https://connect.composio.dev/")) {
              window.open(data.url, "_blank", "noopener");
            }
          } catch {
            /* ignore malformed frames */
          }
        };
        ws.onopen = () => setBus((b) => ({ ...b, connected: true }));
        ws.onclose = () => {
          setBus((b) => ({ ...b, connected: false }));
          if (alive) retryTimer = window.setTimeout(openWs, 2500);
        };
        ws.onerror = () => ws?.close();
      } catch {
        if (alive) retryTimer = window.setTimeout(openWs, 3000);
      }
    };

    void loadHttp();
    openWs();
    return () => {
      alive = false;
      window.clearTimeout(retryTimer);
      ws?.close();
    };
  }, [apiFetch, config.orchestratorUrl, config.clientToken]);

  // Unified Audio Pipeline: Single microphone stream for presence wave, VAD, and dual STT (Whisper + WebSpeech)
  useEffect(() => {
    if (typeof window === "undefined" || state.connection !== "connected" || !navigator.mediaDevices?.getUserMedia) return;

    let audioCtx: AudioContext | null = null;
    let micStream: MediaStream | null = null;
    let analyser: AnalyserNode | null = null;
    let mediaRecorder: MediaRecorder | null = null;
    let mrChunks: Blob[] = [];
    let mrFallbackEnabled = false;
    let mrCheckTimer: number | null = null;
    let isSpeaking = false;
    let speechStartTime = 0;
    let lastSpeechTime = 0;
    let animFrame = 0;
    let active = true;
    let whisperFallbackTimer: number | null = null;
    let recWatchdogTimer: number | null = null;
    let hasLivePcmFrames = false;
    let workletNode: AudioWorkletNode | null = null;
    let scriptNode: ScriptProcessorNode | null = null;
    let sourceNode: MediaStreamAudioSourceNode | null = null;
    let muteGainNode: GainNode | null = null;

    // Optional Web Speech Recognition for instantaneous visual transcripts (gracefully disabled in Electron/offline)
    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    let rec: any = null;
    let recDisabled = false;
    let recConsecutiveErrors = 0;

    const setupUnifiedAudio = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        });
        if (!active) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        micStream = stream;

        let pcmChunks: Float32Array[] = [];
        const preRollRingBuffer: Float32Array[] = [];
        const MAX_PREROLL = 10; // ~420ms pre-roll preserves initial consonants ("F", "M", "S", "L")
        let bargeInStartTime = 0;
        let bleedRmsPeak = 0;
        let bleedBandPeak = 0;
        let whisperInFlight = false;
        let lastUtteranceSentAt = 0;

        const isAudioGated = (now: number) => {
          const curPhase = stateRef.current.phase;
          if (curPhase === "boot" || curPhase === "initiating") return true;
          return isAgentSpeakingGlobally || now - lastAgentSpeechEndTime < 220 || stateRef.current.agentState === "speaking";
        };

        const pushPcmFrame = (copy: Float32Array) => {
          hasLivePcmFrames = true;
          const now = Date.now();
          if (isAudioGated(now)) return;
          if (isSpeaking) {
            pcmChunks.push(copy);
          } else {
            preRollRingBuffer.push(copy);
            if (preRollRingBuffer.length > MAX_PREROLL) {
              preRollRingBuffer.shift();
            }
          }
        };

        const initMediaRecorderBackup = () => {
          if (mediaRecorder || typeof MediaRecorder === "undefined") return;
          try {
            let mimeType = "";
            if (MediaRecorder.isTypeSupported("audio/webm;codecs=opus")) {
              mimeType = "audio/webm;codecs=opus";
            } else if (MediaRecorder.isTypeSupported("audio/webm")) {
              mimeType = "audio/webm";
            } else if (MediaRecorder.isTypeSupported("audio/mp4")) {
              mimeType = "audio/mp4";
            }
            const mr = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
            mr.ondataavailable = (e) => {
              if (e.data && e.data.size > 0) mrChunks.push(e.data);
            };
            mediaRecorder = mr;
            mrFallbackEnabled = true;
          } catch {}
        };

        const startMrUtterance = () => {
          if (!mrFallbackEnabled || hasLivePcmFrames || !mediaRecorder || mediaRecorder.state !== "inactive") return;
          try {
            mrChunks = [];
            mediaRecorder.start();
          } catch {}
        };

        const stopMrUtteranceAndGetBlob = (): Promise<Blob | null> => {
          return new Promise((resolve) => {
            if (!mrFallbackEnabled || !mediaRecorder || mediaRecorder.state === "inactive") {
              resolve(null);
              return;
            }
            const mr = mediaRecorder;
            let settled = false;
            const finish = (blob: Blob | null) => {
              if (settled) return;
              settled = true;
              window.clearTimeout(mrStopTimer);
              mr.removeEventListener("stop", onStop);
              mrChunks = [];
              resolve(blob);
            };
            const onStop = () => {
              const blob = mrChunks.length > 0 ? new Blob(mrChunks, { type: mr.mimeType || "audio/webm" }) : null;
              finish(blob);
            };
            const mrStopTimer = window.setTimeout(() => finish(null), 1000);
            mr.addEventListener("stop", onStop);
            try {
              mr.stop();
            } catch {
              finish(null);
            }
          });
        };

        // 1. Reuse pre-unlocked AudioContext so state is already "running" without blocking on a post-await gesture
        audioCtx = getSharedMicAudioContext() || getSharedPlaybackAudioContext();
        if (audioCtx) {
          if (audioCtx.state === "suspended") {
            try {
              await Promise.race([audioCtx.resume(), new Promise((r) => window.setTimeout(r, 800))]);
            } catch {}
          }

          sourceNode = audioCtx.createMediaStreamSource(stream);
          analyser = audioCtx.createAnalyser();
          analyser.fftSize = 256;
          analyser.smoothingTimeConstant = 0.25;
          sourceNode.connect(analyser);

          muteGainNode = audioCtx.createGain();
          muteGainNode.gain.value = 0;
          muteGainNode.connect(audioCtx.destination);

          // Primary non-throttled capture: AudioWorklet off main thread (safe fallback to ScriptProcessorNode + MediaRecorder)
          let pcmCaptureReady = false;
          if (typeof AudioWorkletNode !== "undefined" && audioCtx.audioWorklet) {
            try {
              const workletSrc = `
                class MaveMicProcessor extends AudioWorkletProcessor {
                  constructor() {
                    super();
                    this._buf = new Float32Array(2048);
                    this._offset = 0;
                  }
                  process(inputs) {
                    const input = inputs[0]?.[0];
                    if (!input) return true;
                    let i = 0;
                    while (i < input.length) {
                      const take = Math.min(input.length - i, this._buf.length - this._offset);
                      this._buf.set(input.subarray(i, i + take), this._offset);
                      this._offset += take;
                      i += take;
                      if (this._offset >= this._buf.length) {
                        const out = this._buf;
                        this.port.postMessage(out.buffer, [out.buffer]);
                        this._buf = new Float32Array(2048);
                        this._offset = 0;
                      }
                    }
                    return true;
                  }
                }
                registerProcessor("mave-mic-processor", MaveMicProcessor);
              `;
              const workletBlob = new Blob([workletSrc], { type: "application/javascript" });
              const workletUrl = URL.createObjectURL(workletBlob);
              try {
                await audioCtx.audioWorklet.addModule(workletUrl);
              } finally {
                URL.revokeObjectURL(workletUrl);
              }
              if (!active) return;
              workletNode = new AudioWorkletNode(audioCtx, "mave-mic-processor");
              activeScriptProcessorKeepAlive = workletNode;
              workletNode.port.onmessage = (ev) => {
                if (!active || !(ev.data instanceof ArrayBuffer)) return;
                pushPcmFrame(new Float32Array(ev.data));
              };
              sourceNode.connect(workletNode);
              workletNode.connect(muteGainNode);
              pcmCaptureReady = true;
            } catch {
              workletNode = null;
            }
          }

          if (!pcmCaptureReady) {
            try {
              scriptNode = audioCtx.createScriptProcessor(2048, 1, 1);
              activeScriptProcessorKeepAlive = scriptNode;
              scriptNode.onaudioprocess = (e) => {
                if (!active) return;
                const channel = e.inputBuffer.getChannelData(0);
                pushPcmFrame(new Float32Array(channel));
              };
              sourceNode.connect(scriptNode);
              scriptNode.connect(muteGainNode);
              pcmCaptureReady = true;
            } catch {
              scriptNode = null;
            }
          }

          if (!pcmCaptureReady) {
            initMediaRecorderBackup();
          } else {
            // If browser throttles ScriptProcessor/Worklet silently for >1.2s while running, arm MediaRecorder backup
            mrCheckTimer = window.setTimeout(() => {
              if (active && !hasLivePcmFrames) {
                initMediaRecorderBackup();
              }
            }, 1200);
          }

          const freqData = new Uint8Array(analyser.frequencyBinCount);
          const timeData = new Float32Array(analyser.fftSize);
          let bandNoiseFloor = 2.4;
          let rmsNoiseFloor = 0.003;

          const syncMicReadyState = () => {
            if (!active || !audioCtx) return;
            const running = audioCtx.state === "running";
            setState((s) => ({
              ...s,
              micActive: running,
              speechWarning: running ? undefined : "Tap anywhere once to enable mic",
            }));
          };
          audioCtx.onstatechange = syncMicReadyState;
          syncMicReadyState();

          const sendRecordedAudio = async (utteranceEndAt: number) => {
            if (!active) return;
            const curPhase = stateRef.current.phase;
            if (curPhase === "boot" || curPhase === "initiating") {
              pcmChunks = [];
              return;
            }

            let audioBlob: Blob | null = null;
            if (pcmChunks.length > 0 && audioCtx) {
              if (mediaRecorder && mediaRecorder.state !== "inactive") {
                void stopMrUtteranceAndGetBlob();
              }
              const snapshot = pcmChunks;
              pcmChunks = [];
              const totalLen = snapshot.reduce((acc, c) => acc + c.length, 0);
              const merged = new Float32Array(totalLen);
              let offset = 0;
              for (const c of snapshot) {
                merged.set(c, offset);
                offset += c.length;
              }
              const minSamples = Math.max(800, Math.round((audioCtx.sampleRate || 16000) * 0.16));
              if (merged.length >= minSamples) {
                const pcm16k = downsampleTo16k(merged, audioCtx.sampleRate);
                audioBlob = encodeWavBlob(pcm16k, 16000);
              }
            } else if (mrFallbackEnabled) {
              audioBlob = await stopMrUtteranceAndGetBlob();
            }

            if (!audioBlob || audioBlob.size < 320) return;
            if (whisperInFlight) return;

            whisperInFlight = true;
            try {
              const arrayBuf = await audioBlob.arrayBuffer();
              const base64Audio = bytesToBase64(new Uint8Array(arrayBuf));
              if (!base64Audio) return;

              const resp = await apiFetch("/mave/audio/transcribe", {
                method: "POST",
                body: JSON.stringify({ audio_base64: base64Audio, language: "en" }),
              });
              if (!resp.ok) return;
              const res = await resp.json();

              const heardRaw = res?.text?.trim();
              const heard = heardRaw ? normalizeSpokenTerms(heardRaw) : "";
              const now = Date.now();
              if (!heard || heard.length < 2) return;

              const latestPhase = stateRef.current.phase;
              const latestAgentState = stateRef.current.agentState;
              if (
                latestPhase === "boot" ||
                latestPhase === "initiating" ||
                isAgentSpeakingGlobally ||
                now - lastAgentSpeechEndTime < 150 ||
                latestAgentState === "speaking" ||
                latestAgentState === "thinking" ||
                isSayInFlight
              ) {
                return;
              }

              if (isEchoOrSilenceHallucination(heard, lastAgentUtteredText || stateRef.current.agentLine, lastUserVocalEnergyTime, now)) {
                return;
              }

              // Cancel pending WebSpeech fallback since authoritative local ASR finished
              if (whisperFallbackTimer !== null) {
                window.clearTimeout(whisperFallbackTimer);
                whisperFallbackTimer = null;
              }

              // Deduplicate against an utterance already dispatched by WebSpeech for this same speech window
              if (lastUtteranceSentAt >= utteranceEndAt - 350 && now - lastSayTriggerTime < 1800) {
                return;
              }

              if (active && now - lastSayTriggerTime > 650) {
                lastSayTriggerTime = now;
                lastUtteranceSentAt = now;
                setState((s) => ({ ...s, userLine: heard }));
                void sayRef.current?.(heard, "voice");
              }
            } catch (err) {
              console.warn("Local Whisper STT transcription error:", err);
            } finally {
              whisperInFlight = false;
            }
          };

          const tick = () => {
            if (!active) return;
            try {
              const now = Date.now();
              if (audioCtx && audioCtx.state === "suspended") {
                void audioCtx.resume().catch(() => {});
              }

              const curPhase = stateRef.current.phase;
              if (curPhase === "boot" || curPhase === "initiating") {
                levels.current.user = 0;
                isSpeaking = false;
                pcmChunks = [];
                bargeInStartTime = 0;
                animFrame = requestAnimationFrame(tick);
                return;
              }

              if (analyser) {
                analyser.getByteFrequencyData(freqData);
                analyser.getFloatTimeDomainData(timeData);

                const bandEnd = Math.min(24, freqData.length);
                let bandSum = 0;
                for (let i = 1; i < bandEnd; i++) bandSum += freqData[i];
                const speechBandAvg = bandSum / Math.max(1, bandEnd - 1);

                let sqSum = 0;
                for (let i = 0; i < timeData.length; i++) sqSum += timeData[i] * timeData[i];
                const timeRms = Math.sqrt(sqSum / timeData.length);

                const isAgentActive =
                  isAgentSpeakingGlobally ||
                  now - lastAgentSpeechEndTime < 220 ||
                  stateRef.current.agentState === "speaking";

                // Barge-in: observe speaker-bleed baseline for 1.4s, then require sustained close-mic voice (>=380ms)
                if (isAgentActive) {
                  levels.current.user = 0;
                  const elapsedSinceSpeakStart = now - lastAgentSpeechStartTime;
                  if (elapsedSinceSpeakStart <= 1400) {
                    bleedRmsPeak = Math.max(bleedRmsPeak, timeRms);
                    bleedBandPeak = Math.max(bleedBandPeak, speechBandAvg);
                    bargeInStartTime = 0;
                  } else {
                    const rmsThreshold = Math.max(0.18, bleedRmsPeak * 2.2);
                    const bandThreshold = Math.max(68, bleedBandPeak * 1.7, bandNoiseFloor * 10);
                    const bargeTriggered = timeRms > rmsThreshold && speechBandAvg > bandThreshold;
                    if (bargeTriggered) {
                      if (bargeInStartTime === 0) bargeInStartTime = now;
                      if (now - bargeInStartTime >= 380) {
                        bargeInStartTime = 0;
                        bleedRmsPeak = 0;
                        bleedBandPeak = 0;
                        stopCurrentSpeech();
                        lastAgentSpeechEndTime = 0;
                        setState((s) => ({ ...s, agentState: "listening", micActive: true }));
                        isSpeaking = true;
                        speechStartTime = now;
                        pcmChunks = [];
                        lastSpeechTime = now;
                        startMrUtterance();
                      }
                    } else {
                      bargeInStartTime = 0;
                    }
                  }
                  animFrame = requestAnimationFrame(tick);
                  return;
                }

                bargeInStartTime = 0;
                bleedRmsPeak = 0;
                bleedBandPeak = 0;

                if (stateRef.current.agentState === "thinking") {
                  levels.current.user = 0;
                  animFrame = requestAnimationFrame(tick);
                  return;
                }

                const norm = Math.max(Math.min(1, speechBandAvg / 55), Math.min(1, timeRms * 18));
                levels.current.user = norm > 0.02 ? norm : 0;

                const speechTriggered =
                  speechBandAvg > Math.max(2.6, bandNoiseFloor * 1.55) ||
                  timeRms > Math.max(0.0045, rmsNoiseFloor * 1.65);

                // Adaptive noise floor (adapts during silence AND recovers if continuous fan/AC locks VAD >4s)
                if (!speechTriggered && !isSpeaking) {
                  bandNoiseFloor = Math.max(1.8, Math.min(18.0, bandNoiseFloor * 0.95 + speechBandAvg * 0.05));
                  rmsNoiseFloor = Math.max(0.002, Math.min(0.035, rmsNoiseFloor * 0.95 + timeRms * 0.05));
                } else if (isSpeaking && now - speechStartTime > 4000 && timeRms < 0.045) {
                  bandNoiseFloor = Math.max(1.8, Math.min(18.0, bandNoiseFloor * 0.95 + speechBandAvg * 0.05));
                  rmsNoiseFloor = Math.max(0.002, Math.min(0.035, rmsNoiseFloor * 0.95 + timeRms * 0.05));
                }

                if (speechTriggered) {
                  lastUserVocalEnergyTime = now;
                  if (!isSpeaking) {
                    isSpeaking = true;
                    speechStartTime = now;
                    pcmChunks = [...preRollRingBuffer];
                    startMrUtterance();
                  }
                  lastSpeechTime = now;
                  // Flush long utterances after 6.5s so STT stays responsive
                  if (now - speechStartTime > 6500 || pcmChunks.length > 160) {
                    isSpeaking = false;
                    void sendRecordedAudio(now);
                  }
                } else if (isSpeaking && now - lastSpeechTime > 400) {
                  isSpeaking = false;
                  void sendRecordedAudio(now);
                }
              } else {
                levels.current.user = 0;
                if (isSpeaking) {
                  isSpeaking = false;
                  pcmChunks = [];
                }
              }
            } catch {}
            animFrame = requestAnimationFrame(tick);
          };
          animFrame = requestAnimationFrame(tick);
        } else {
          initMediaRecorderBackup();
        }

        // 2. Optional Web Speech API for instantaneous live text display
        if (SpeechRec) {
          try {
            rec = new SpeechRec();
            recRef.current = rec;
            recGlobalRef = rec;
            rec.continuous = true;
            rec.interimResults = true;
            rec.lang = "en-US";

            const canRunSpeechRec = () =>
              active &&
              !recDisabled &&
              stateRef.current.phase !== "boot" &&
              stateRef.current.phase !== "initiating" &&
              stateRef.current.agentState === "listening" &&
              !isAgentSpeakingGlobally;

            rec.onresult = (e: any) => {
              const now = Date.now();
              recConsecutiveErrors = 0;
              const curPhase = stateRef.current.phase;
              const curAgentState = stateRef.current.agentState;
              if (
                curPhase === "boot" ||
                curPhase === "initiating" ||
                isAgentSpeakingGlobally ||
                now - lastAgentSpeechEndTime < 220 ||
                curAgentState === "speaking" ||
                curAgentState === "thinking"
              ) {
                return;
              }

              let interimText = "";
              let finalText = "";
              for (let i = e.resultIndex; i < e.results.length; ++i) {
                const transcript = e.results[i][0]?.transcript || "";
                if (e.results[i].isFinal) finalText += transcript;
                else interimText += transcript;
              }
              const rawHeard = (finalText || interimText).trim();
              if (!rawHeard || rawHeard.length < 2) return;
              const heard = normalizeSpokenTerms(rawHeard);

              // Acoustic self-echo filter
              if (isEchoOrSilenceHallucination(heard, lastAgentUtteredText || stateRef.current.agentLine, lastUserVocalEnergyTime, now)) {
                return;
              }

              if (active) {
                setState((s) => ({ ...s, userLine: heard }));
              }

              const cleanFinal = finalText.trim() ? normalizeSpokenTerms(finalText.trim()) : "";

              if (
                cleanFinal &&
                cleanFinal.length >= 2 &&
                active &&
                now - lastSayTriggerTime > 650
              ) {
                // Give local Faster-Whisper / Phonon-2 first priority; fall back cleanly if unavailable
                if (whisperFallbackTimer !== null) window.clearTimeout(whisperFallbackTimer);
                whisperFallbackTimer = window.setTimeout(() => {
                  whisperFallbackTimer = null;
                  const latestNow = Date.now();
                  const latestPhase = stateRef.current.phase;
                  const latestState = stateRef.current.agentState;
                  if (
                    active &&
                    !whisperInFlight &&
                    latestPhase !== "boot" &&
                    latestPhase !== "initiating" &&
                    latestState !== "thinking" &&
                    latestState !== "speaking" &&
                    !isAgentSpeakingGlobally &&
                    !isSayInFlight &&
                    latestNow - lastSayTriggerTime > 650
                  ) {
                    lastSayTriggerTime = latestNow;
                    lastUtteranceSentAt = latestNow;
                    setState((s) => ({ ...s, userLine: cleanFinal }));
                    void sayRef.current?.(cleanFinal, "voice");
                  }
                }, 650);
              }
            };

            rec.onerror = (ev: any) => {
              isRecRunningRef.current = false;
              isRecRunningGlobal = false;
              const errCode = String(ev?.error || "");
              if (errCode === "aborted") return;
              recConsecutiveErrors += 1;
              if (
                errCode === "not-allowed" ||
                errCode === "service-not-allowed" ||
                errCode === "audio-capture" ||
                recConsecutiveErrors >= 3
              ) {
                // Electron / offline browsers lack cloud WebSpeech keys — stop polling so local ASR owns mic cleanly
                recDisabled = true;
              }
            };

            rec.onend = () => {
              isRecRunningRef.current = false;
              isRecRunningGlobal = false;
              if (canRunSpeechRec()) {
                window.setTimeout(() => {
                  if (!canRunSpeechRec() || isRecRunningGlobal) return;
                  try {
                    rec.start();
                    isRecRunningRef.current = true;
                    isRecRunningGlobal = true;
                  } catch {}
                }, 160);
              }
            };

            if (canRunSpeechRec()) {
              rec.start();
              isRecRunningRef.current = true;
              isRecRunningGlobal = true;
            }

            recWatchdogTimer = window.setInterval(() => {
              if (!rec || recDisabled) return;
              if (canRunSpeechRec() && !isRecRunningGlobal) {
                try {
                  rec.start();
                  isRecRunningRef.current = true;
                  isRecRunningGlobal = true;
                } catch {}
              }
            }, 1500);
          } catch {
            /* Handled gracefully by local Whisper STT */
          }
        }
      } catch (err) {
        console.warn("Unified microphone setup error:", err);
        setState((s) => ({
          ...s,
          micActive: false,
          speechWarning: "Microphone permission needed — tap an option or allow mic access",
        }));
      }
    };

    void setupUnifiedAudio();

    return () => {
      active = false;
      cancelAnimationFrame(animFrame);
      levels.current.user = 0;
      if (mrCheckTimer !== null) {
        window.clearTimeout(mrCheckTimer);
        mrCheckTimer = null;
      }
      if (whisperFallbackTimer !== null) {
        window.clearTimeout(whisperFallbackTimer);
        whisperFallbackTimer = null;
      }
      if (recWatchdogTimer !== null) {
        window.clearInterval(recWatchdogTimer);
        recWatchdogTimer = null;
      }
      if (mediaRecorder && mediaRecorder.state !== "inactive") {
        try { mediaRecorder.stop(); } catch {}
      }
      if (workletNode) {
        try {
          workletNode.port.onmessage = null;
          workletNode.disconnect();
        } catch {}
        if (activeScriptProcessorKeepAlive === workletNode) {
          activeScriptProcessorKeepAlive = null;
        }
      }
      if (scriptNode) {
        try { scriptNode.disconnect(); } catch {}
        if (activeScriptProcessorKeepAlive === scriptNode) {
          activeScriptProcessorKeepAlive = null;
        }
      }
      if (sourceNode) {
        try { sourceNode.disconnect(); } catch {}
      }
      if (muteGainNode) {
        try { muteGainNode.disconnect(); } catch {}
      }
      if (micStream) {
        micStream.getTracks().forEach((t) => t.stop());
      }
      if (rec) {
        try { rec.abort(); } catch {}
        recRef.current = null;
        recGlobalRef = null;
        isRecRunningRef.current = false;
        isRecRunningGlobal = false;
      }
    };
  }, [state.connection, apiFetch]);

  // Ensure speech recognition is running whenever state.agentState transitions to 'listening' outside boot
  useEffect(() => {
    if (
      state.connection === "connected" &&
      state.phase !== "boot" &&
      state.phase !== "initiating" &&
      state.agentState === "listening" &&
      !isAgentSpeakingGlobally
    ) {
      if (recRef.current && !isRecRunningRef.current) {
        try {
          recRef.current.start();
          isRecRunningRef.current = true;
          isRecRunningGlobal = true;
        } catch {}
      }
    }
  }, [state.agentState, state.connection, state.phase]);

  // Monitor MAVE autonomous neural stack installer immediately from preflight and alert user of errors
  useEffect(() => {
    let cancelled = false;
    let intervalId: number | null = null;

    const checkInstaller = async () => {
      try {
        const res = await apiFetch("/mave/installer/status");
        if (!res.ok || cancelled) return;
        const data = await res.json();
        if (cancelled) return;

        const isReady =
          data.all_ready === true ||
          data.status === "ready" ||
          data.percent >= 100 ||
          (data.piper_ready && (data.brain_ready || data.ollama_ready));

        // If status is idle and models are not ready, kick off self-installation proactively
        if (data.status === "idle" && !isReady) {
          void apiFetch("/mave/installer/start", { method: "POST" });
        }

        if (data.error_type) {
          const errMsg = data.error_message || `Installation paused: ${data.error_type} error.`;
          setState((s) => ({
            ...s,
            error: errMsg,
            installerStatus: "error",
            installerMessage: errMsg,
            installerReady: false,
          }));
        } else if (
          data.status === "downloading" ||
          data.status === "installing" ||
          data.status === "pulling" ||
          data.status === "checking"
        ) {
          setState((s) => ({
            ...s,
            error: undefined,
            installerStatus: data.status,
            installerPercent: data.percent,
            installerComponent: data.component,
            installerComponentLabel: data.component_label,
            installerMessage: data.message,
            installerReady: false,
            installerEtaSeconds: typeof data.eta_seconds === "number" ? data.eta_seconds : undefined,
            speechWarning: `${data.percent}% — ${data.message}`,
          }));
        } else if (isReady) {
          if (intervalId !== null) {
            window.clearInterval(intervalId);
            intervalId = null;
          }
          setState((s) => ({
            ...s,
            error: undefined,
            installerStatus: "ready",
            installerPercent: 100,
            installerComponent: "ready",
            installerComponentLabel: "Ready",
            installerMessage: "Ready",
            installerReady: true,
            installerEtaSeconds: 0,
            speechWarning: undefined,
          }));
        }
      } catch {}
    };

    intervalId = window.setInterval(checkInstaller, 1500);
    void checkInstaller();
    return () => {
      cancelled = true;
      if (intervalId !== null) window.clearInterval(intervalId);
    };
  }, [apiFetch]);

  // Single authoritative transition from Boot -> Operator Welcome once installer is ready (minimum 6s dwell)
  useEffect(() => {
    const readyNow =
      state.installerReady ||
      state.installerStatus === "ready" ||
      (state.installerPercent != null && state.installerPercent >= 100);
    if (state.phase !== "boot" || !readyNow || transitionedToWelcomeRef.current) return;

    transitionedToWelcomeRef.current = true;
    if (bootTransitionTimerRef.current !== null) {
      window.clearTimeout(bootTransitionTimerRef.current);
    }
    const elapsed = bootEnteredAtRef.current > 0 ? Math.max(0, Date.now() - bootEnteredAtRef.current) : 0;
    const waitMs = Math.max(550, MIN_BOOT_DWELL_MS - elapsed);

    bootTransitionTimerRef.current = window.setTimeout(() => {
      bootTransitionTimerRef.current = null;
      if (stateRef.current.phase !== "boot") return;
      sound.fadeOutWake(0.45);
      const userName = userNameRef.current || "Shivam";
      const greeting = `Hello, ${userName}. You're about to meet MAVE. A few quick questions first, and then it's all yours.`;
      setState((s) => ({
        ...s,
        phase: "operator_welcome",
        agentState: "thinking",
        agentLine: greeting,
        chips: ["Let's begin"],
        error: undefined,
        speechProgress: 0,
      }));

      speakTextWithOperator(
        greeting,
        () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
        (lvl) => {
          levels.current.agent = lvl;
        },
        () => setState((s) => ({ ...s, agentState: "speaking" })),
        (progress, durationMs) => setState((s) => ({ ...s, speechProgress: progress, speechDurationMs: durationMs })),
      );
    }, waitMs);
  }, [state.phase, state.installerReady, state.installerStatus, state.installerPercent]);

  useEffect(() => {
    return () => {
      if (bootTransitionTimerRef.current !== null) {
        window.clearTimeout(bootTransitionTimerRef.current);
        bootTransitionTimerRef.current = null;
      }
    };
  }, []);

  const cleanAndRetry = useCallback(async () => {
    setState((s) => ({
      ...s,
      error: undefined,
      installerStatus: "checking",
      installerMessage: "Cleaning caches and checking space…",
      installerReady: false,
    }));
    try {
      await apiFetch("/mave/installer/clean", { method: "POST" });
      await apiFetch("/mave/installer/start", { method: "POST" });
      const res = await apiFetch("/mave/installer/status");
      if (res.ok) {
        const data = await res.json();
        if (data.error_type) {
          const errMsg = data.error_message || `Installation paused: ${data.error_type} error.`;
          setState((s) => ({
            ...s,
            error: errMsg,
            installerStatus: "error",
            installerMessage: errMsg,
            installerReady: false,
          }));
        } else if (data.status === "ready" || (data.piper_ready && data.ollama_ready)) {
          setState((s) => ({
            ...s,
            error: undefined,
            installerStatus: "ready",
            installerReady: true,
            installerPercent: 100,
          }));
        }
      }
    } catch (e) {
      console.error("Clean and retry error:", e);
    }
  }, [apiFetch]);

  /** live3: Fish's client protocol takes text as a `user.message` on the `client-event` topic. */
  const sendFish = useCallback(async (text: string) => {
    const payload = new TextEncoder().encode(JSON.stringify({ type: "user.message", text }));
    await room.current?.localParticipant.publishData(payload, { reliable: true, topic: "client-event" });
  }, []);

  const readAgent = useCallback((p: Participant) => {
    const a = p.attributes;
    setState((s) => ({
      ...s,
      agentState: (a["lk.agent.state"] as AgentState) ?? s.agentState,
      phase: ((a["mave.phase"] ?? a["os1.phase"]) as Phase) ?? s.phase,
      chips: parseJson(a["mave.chips"] ?? a["os1.chips"], s.chips),
      work: parseJson(a["mave.work"] ?? a["os1.work"], s.work),
      voice: (a["mave.voice"] ?? a["os1.voice"]) ?? s.voice,
    }));
    if ((a["mave.handoff"] ?? a["os1.handoff"]) === "live3" && engine.current === "drama3" && !switching.current) {
      switching.current = true;
      void (async () => {
        await room.current?.disconnect();
        await connectRef.current();
        switching.current = false;
      })();
    }
  }, []);

  const connect = useCallback(
    async (name?: string, storageDir?: string) => {
      // Unlock WebAudio synchronously inside the "Begin" click/submit gesture
      unlockAudioEngineSync();
      const resolvedName = (name || "").trim() || "Shivam";
      userNameRef.current = resolvedName;
      transitionedToWelcomeRef.current = false;
      setState((s) => ({ ...s, connection: "connecting", error: undefined, storageDir }));
      const prewarmGreetingChunks = () => {
        const greeting = `Hello, ${resolvedName}. You're about to meet MAVE. A few quick questions first, and then it's all yours.`;
        for (const chunk of splitSpeechChunks(greeting)) {
          void apiFetch("/mave/voice/synthesize-local", {
            method: "POST",
            body: JSON.stringify({
              text: chunk,
              voice_gender: "male",
              voice_key: "operator_male",
              speed: 0.93,
            }),
          }).catch(() => {});
        }
      };

      try {
        const resp = await apiFetch("/mave/token", {
          method: "POST",
          body: JSON.stringify({ name: resolvedName, storage_dir: storageDir }),
        });
        if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail ?? `token ${resp.status}`);
        const t = (await resp.json()) as TokenResponse;
        const { url, token } = t;
        engine.current = t.engine ?? "drama3";
        events.current?.close();
        events.current = null;

        if (t.engine === "local" || url === "local") {
          // Play the iconic MAVE boot wake sound
          sound.wake();
          const bootStartedAt = Date.now();
          bootEnteredAtRef.current = bootStartedAt;

          // Transition to the iconic MAVE Boot screen: Initializing your MAVE
          setState((s) => ({
            ...s,
            connection: "connected",
            phase: "boot",
            bootStartedAt,
            installerStatus: "checking",
            installerPercent: 6,
            installerReady: false,
            error: undefined,
          }));

          // Trigger MAVE autonomous background self-installation with storage location
          void apiFetch("/mave/installer/start", {
            method: "POST",
            body: JSON.stringify({ storage_dir: storageDir }),
          }).then(async () => {
            try {
              const st = await apiFetch("/mave/installer/status");
              if (st.ok) {
                const d = await st.json();
                setState((s) => ({
                  ...s,
                  installerStatus: d.status,
                  installerPercent: d.percent ?? 100,
                  installerReady: d.status === "ready" || d.all_ready === true || (d.percent != null && d.percent >= 100),
                  installerEtaSeconds: typeof d.eta_seconds === "number" ? d.eta_seconds : 0,
                }));
              }
            } catch {}
          });

          void ensureVoicesLoaded().then(() => {
            resolveOperatorVoice();
            resolveMaveVoice();
          });

          prewarmGreetingChunks();

          return;
        }

        const r = new Room({ adaptiveStream: true, dynacast: true });
        room.current = r;
        r.on(RoomEvent.ParticipantAttributesChanged, (_changed, p) => {
          if (p !== r.localParticipant) readAgent(p);
        });
        r.on(RoomEvent.ParticipantConnected, (p: RemoteParticipant) => readAgent(p));
        r.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
          if (track.kind === Track.Kind.Audio) document.body.appendChild(track.attach());
        });
        r.on(RoomEvent.ConnectionStateChanged, (cs) => {
          if (cs === ConnectionState.Disconnected && !switching.current) setState((s) => ({ ...s, connection: "idle" }));
        });
        r.registerTextStreamHandler("lk.transcription", async (reader, participant) => {
          const mine = participant.identity === r.localParticipant.identity;
          let text = "";
          for await (const delta of reader) {
            text += delta;
            const line = text.trim();
            setState((s) => (mine ? { ...s, userLine: line } : { ...s, agentLine: line }));
          }
        });

        await r.connect(url, token);
        await r.localParticipant.setMicrophoneEnabled(true);
        r.remoteParticipants.forEach(readAgent);
        if (engine.current === "live3") {
          setState((s) => ({ ...s, phase: "active" }));
          if (t.brain_url && t.session_id) {
            const pollUrl = `${t.brain_url}/mave/sessions/${t.session_id}/poll`;
            const headers = config.clientToken ? { Authorization: `Bearer ${config.clientToken}` } : undefined;
            const timer = window.setInterval(async () => {
              try {
                const res = await fetch(pollUrl, { headers });
                if (!res.ok) return;
                const data = (await res.json()) as { chips: string[]; events: { type: string; [k: string]: unknown }[] };
                setState((s) => ({ ...s, chips: data.chips }));
                for (const ev of data.events) {
                  if (ev.type === "work") setState((s) => ({ ...s, work: ev.items as WorkItem[] }));
                  else if (ev.type === "phase") setState((s) => ({ ...s, phase: ev.phase as Phase }));
                  else if (ev.type === "narrate") void sendFish(ev.text as string);
                }
              } catch {
                /* transient */
              }
            }, 1000);
            events.current = { close: () => window.clearInterval(timer) };
          }
        }
        setState((s) => ({ ...s, connection: "connected" }));
      } catch {
        engine.current = "local";
        sound.wake();
        const bootStartedAt = Date.now();
        bootEnteredAtRef.current = bootStartedAt;
        // Transition to the iconic MAVE Boot screen: Initializing your MAVE
        setState((s) => ({
          ...s,
          connection: "connected",
          phase: "boot",
          bootStartedAt,
          error: undefined,
        }));
        void ensureVoicesLoaded().then(() => {
          resolveOperatorVoice();
          resolveMaveVoice();
        });

        // Trigger autonomous self-installation & connection pipeline
        void apiFetch("/mave/installer/start", {
          method: "POST",
          body: JSON.stringify({ storage_dir: storageDir }),
        });

        prewarmGreetingChunks();
      }
    },
    [apiFetch, config.clientToken, readAgent, sendFish],
  );
  connectRef.current = connect;

  /** A tapped say-chip is sent as if spoken (and also checked by orchestrator pills). */
  const say = useCallback(
    async (phrase: string, source: "tap" | "voice" = "tap") => {
      const cleanPhrase = phrase?.trim();
      if (!cleanPhrase) return;
      const now = Date.now();
      const lower = cleanPhrase.toLowerCase();

      // Voice transcriptions must never interrupt active speech/thinking unless barge-in already occurred
      if (
        source === "voice" &&
        (isAgentSpeakingGlobally ||
          stateRef.current.agentState === "speaking" ||
          stateRef.current.agentState === "thinking")
      ) {
        return;
      }

      // Guard against double-dispatches from simultaneous STT / tap events
      if (isSayInFlight && now - lastDispatchedPhraseTime < 600) return;
      if (now - lastDispatchedPhraseTime < 1200 && lower === lastDispatchedPhrase.toLowerCase()) {
        return;
      }
      isSayInFlight = true;
      lastDispatchedPhrase = cleanPhrase;
      lastDispatchedPhraseTime = now;

      const updateProgress = (progress: number, durationMs: number) => {
        setState((s) => ({ ...s, speechProgress: progress, speechDurationMs: durationMs }));
      };

      try {
        if (source === "tap") {
          stopCurrentSpeech();
        }

        setState((s) => ({ ...s, userLine: cleanPhrase }));

      // Local execution fallback: works whenever local engine is set or room is not live
      if (engine.current === "local" || !room.current || room.current.state !== ConnectionState.Connected) {
        const currentPhase = stateRef.current.phase;
        const currentChips = stateRef.current.chips;

        // Handle navigation back to conversation from any surface (post-onboarding only)
        if (
          currentPhase === "active" &&
          (lower === "back to talking" ||
            lower === "back" ||
            lower === "close canvas" ||
            lower === "close inbox" ||
            lower === "let's talk")
        ) {
          stopCurrentSpeech();
          const reply = "I'm right here with you.";
          setBus((b) => ({ ...b, activeSurface: "conversation" }));
          setState((s) => ({
            ...s,
            phase: "active",
            agentLine: reply,
            agentState: "thinking",
            speechProgress: 0,
            chips: ["Check my inbox", "What can you do?", "Look at my computer"],
          }));
          speakTextWithMave(
            reply,
            () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
            (lvl) => {
              levels.current.agent = lvl;
            },
            () => setState((s) => ({ ...s, agentState: "speaking" })),
            undefined,
            updateProgress,
          );
          return;
        }

        // High-fidelity intelligent onboarding turn director
        if (
          currentPhase === "operator_welcome" ||
          currentPhase === "operator_q1" ||
          currentPhase === "operator_q1_hesitance" ||
          currentPhase === "operator_q2" ||
          currentPhase === "operator_q3"
        ) {
          const tappedChip = currentChips.find((c) => c.toLowerCase() === lower);
          try {
            const res = await apiFetch("/mave/onboarding/turn", {
              method: "POST",
              body: JSON.stringify({
                phase: currentPhase,
                user_text: phrase,
                tapped_chip: tappedChip || (currentChips.includes(phrase) ? phrase : undefined),
              }),
            });

            if (res.ok) {
              const data = await res.json();
              if (data.action === "ignore") {
                // Reject silence, micro-noise, or empty speech hallucinations without breaking ongoing playback
                setState((s) => ({
                  ...s,
                  agentState: isAgentSpeakingGlobally ? "speaking" : "listening",
                  userLine: "",
                }));
                return;
              }

              stopCurrentSpeech();

              const rawGender = (data.persona_gender ?? data.voice_gender) as string | undefined;
              const chosenGender: "male" | "female" =
                rawGender === "male" ? "male" : rawGender === "female" ? "female" : activeMaveVoiceGender;
              const chosenVoiceKey =
                data.voice_key || (chosenGender === "male" ? "voice_male" : activeMaveVoiceKey);
              activeMaveVoiceGender = chosenGender;
              activeMaveVoiceKey = chosenVoiceKey;
              if (typeof data.voice_speed === "number" && Number.isFinite(data.voice_speed)) {
                activeMaveVoiceSpeed = data.voice_speed;
              }
              if (data.voice_gender || data.persona_gender || data.voice_key || data.mood) {
                setBus((b) => ({
                  ...b,
                  mood: data.mood ?? b.mood,
                  profile: {
                    ...b.profile,
                    personaGender: chosenGender,
                    voiceGender: chosenGender,
                  },
                  voice: {
                    ...b.voice,
                    voiceKey: chosenVoiceKey,
                    voiceGender: chosenGender,
                    personaGender: chosenGender,
                  },
                }));
              }

              if (data.is_handoff) {
                setState((s) => ({
                  ...s,
                  agentState: "thinking",
                  agentLine: data.operator_reply,
                  userLine: phrase,
                  voice: chosenVoiceKey,
                  voiceGender: chosenGender,
                  personaGender: chosenGender,
                  speechProgress: 0,
                  chips: [],
                }));

                let enteredInitiating = false;
                let handoffSafetyTimer: number | null = null;
                const enterInitiating = () => {
                  if (enteredInitiating) return;
                  enteredInitiating = true;
                  if (handoffSafetyTimer !== null) {
                    window.clearTimeout(handoffSafetyTimer);
                    handoffSafetyTimer = null;
                  }
                  setState((s) => ({
                    ...s,
                    phase: "initiating",
                    agentState: "thinking",
                    agentLine: "",
                    userLine: "",
                    speechProgress: 0,
                    chips: [],
                  }));
                  window.setTimeout(() => {
                    const wakeLine = "Hello, I'm here.";
                    setState((s) => ({
                      ...s,
                      phase: "naming",
                      agentName: "MAVE",
                      voiceGender: chosenGender,
                      personaGender: chosenGender,
                      voice: chosenVoiceKey,
                      agentState: "thinking",
                      agentLine: wakeLine,
                      userLine: "",
                      speechProgress: 0,
                      chips: ["Continue"],
                    }));
                    speakTextWithMave(
                      wakeLine,
                      () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
                      (lvl) => {
                        levels.current.agent = lvl;
                      },
                      () => setState((s) => ({ ...s, agentState: "speaking" })),
                      chosenGender,
                      updateProgress,
                    );
                  }, 2400);
                };

                handoffSafetyTimer = window.setTimeout(enterInitiating, 9000);
                speakTextWithOperator(
                  data.operator_reply,
                  enterInitiating,
                  (lvl) => {
                    levels.current.agent = lvl;
                  },
                  () => setState((s) => ({ ...s, agentState: "speaking" })),
                  updateProgress,
                );
                return;
              }

              // Normal progression or clarification
              setState((s) => ({
                ...s,
                phase: data.next_phase as Phase,
                agentState: "thinking",
                agentLine: data.operator_reply,
                userLine: data.action === "advance" ? "" : phrase,
                voice: chosenVoiceKey,
                voiceGender: chosenGender,
                personaGender: chosenGender,
                speechProgress: 0,
                chips: data.chips || [],
              }));

              speakTextWithOperator(
                data.operator_reply,
                () => setState((s) => ({ ...s, agentState: "listening", userLine: "", speechProgress: 1 })),
                (lvl) => {
                  levels.current.agent = lvl;
                },
                () => setState((s) => ({ ...s, agentState: "speaking" })),
                updateProgress,
              );
              return;
            } else {
              setState((s) => ({ ...s, agentState: "listening" }));
              return;
            }
          } catch (err) {
            console.warn("Onboarding director request error:", err);
            setState((s) => ({ ...s, agentState: "listening" }));
            return;
          }
        }

        stopCurrentSpeech();

        // Naming screen interactions - continue to active MAVE conversation
        if (
          currentPhase === "naming" ||
          currentChips.includes("Continue") ||
          currentChips.includes("Let's pick another") ||
          currentChips.includes("Keep Mave") ||
          currentChips.includes("Keep Samantha") ||
          currentChips.includes("I love it")
        ) {
          if (lower.includes("another") || lower.includes("pick") || lower.includes("different") || lower.includes("else")) {
            const altReply = "MAVE is who I am. Shall we continue?";
            setState((s) => ({
              ...s,
              phase: "naming",
              agentName: "MAVE",
              agentState: "thinking",
              agentLine: "",
              speechProgress: 0,
              chips: ["Continue"],
            }));
            speakTextWithMave(
              altReply,
              () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
              (lvl) => {
                levels.current.agent = lvl;
              },
              () => setState((s) => ({ ...s, agentState: "speaking" })),
              undefined,
              updateProgress,
            );
            return;
          }

          if (
            lower.includes("continue") ||
            lower.includes("love") ||
            lower.includes("keep") ||
            lower.includes("like") ||
            lower.includes("yes") ||
            lower.includes("begin") ||
            lower.includes("mave") ||
            lower.includes("good") ||
            lower.includes("sure") ||
            lower.includes("okay") ||
            lower.includes("ok") ||
            lower.includes("perfect") ||
            lower.includes("yeah") ||
            lower.includes("great") ||
            lower.includes("i do") ||
            lower.includes("sounds good") ||
            lower === "continue"
          ) {
            const isMale = activeMaveVoiceGender === "male";
            const welcome = isMale
              ? "I'm MAVE. It's great to meet you. I'm connected to your computer, files, and routines. What should we look at together?"
              : "I'm MAVE. It's so lovely to meet you. I'm connected to your computer, files, and routines. What should we look at together?";
            setState((s) => ({
              ...s,
              phase: "active",
              agentName: "MAVE",
              voiceGender: activeMaveVoiceGender,
              personaGender: activeMaveVoiceGender,
              agentState: "thinking",
              agentLine: welcome,
              speechProgress: 0,
              chips: ["Check my inbox", "What can you do?", "Look at my computer"],
            }));
            setBus((b) => ({ ...b, activeSurface: "conversation" }));
            speakTextWithMave(
              welcome,
              () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
              (lvl) => {
                levels.current.agent = lvl;
              },
              () => setState((s) => ({ ...s, agentState: "speaking" })),
              undefined,
              updateProgress,
            );
            return;
          }

          // If in naming phase and input wasn't recognized, stay in naming phase with Continue chip
          setState((s) => ({
            ...s,
            phase: "naming",
            agentName: "MAVE",
            agentState: "listening",
            agentLine: "",
            chips: ["Continue"],
          }));
          return;
        }

        // Unified Mave Chat + Action router
        setState((s) => ({ ...s, agentState: "thinking" }));

        // Real on-demand camera glance if visual prompt (post-onboarding only, debounced)
        let cameraImage: string | undefined = undefined;
        if (
          stateRef.current.phase === "active" &&
          (lower.includes("look at me") ||
            lower.includes("see me") ||
            lower.includes("through camera") ||
            lower.includes("my camera") ||
            lower.includes("what am i wearing") ||
            lower.includes("holding"))
        ) {
          const now = Date.now();
          if (now - lastCameraCaptureRef.current > 12000) {
            lastCameraCaptureRef.current = now;
            cameraImage = (await captureWebcamSnapshot()) ?? undefined;
          }
        }

        try {
          const chatRes = await apiFetch("/mave/chat", {
            method: "POST",
            body: JSON.stringify({
              phrase,
              history: [],
              model: "mave-smart",
              camera_image: cameraImage,
            }),
          }).then((r) => r.json());

          if (chatRes) {
            const reply = chatRes.reply || "I'm right here with you.";
            let nextChips = ["Check my inbox", "What can you do?", "Look at my computer"];

            if (chatRes.target === "surface" && chatRes.action) {
              setBus((b) => ({ ...b, activeSurface: chatRes.action as ActiveSurface }));
              setState((s) => ({ ...s, phase: "active" }));
              if (chatRes.action === "your_computer") {
                nextChips = ["Let me drive", "Check my downloads", "Back to talking"];
              } else if (chatRes.action === "her_computer") {
                nextChips = ["Show me your research", "Check the newsletters", "Back to talking"];
              } else if (chatRes.action === "memory") {
                nextChips = ["Remember that I love jazz", "What do you remember about me?", "Back to talking"];
              }
            } else if (chatRes.target === "inbox" && (chatRes.action === "open_inbox" || chatRes.surface === "inbox_cascade")) {
              setBus((b) => ({ ...b, activeSurface: "inbox_cascade" }));
              setState((s) => ({ ...s, phase: "active" }));
              nextChips = ["Read email from Mom", "Trash the newsletters", "Back to talking"];
            } else if (
              chatRes.target === "canvas" ||
              (chatRes.target === "inbox" && chatRes.action === "open") ||
              chatRes.surface === "made_just_now"
            ) {
              setBus((b) => ({ ...b, activeSurface: "made_just_now" }));
              setState((s) => ({ ...s, phase: "active" }));
              nextChips = ["Play it", "A little softer", "Back to talking"];
            } else if (chatRes.target === "memory" || chatRes.surface === "memory") {
              setBus((b) => ({ ...b, activeSurface: "memory" }));
              setState((s) => ({ ...s, phase: "active" }));
              nextChips = ["Remember that I love jazz", "What do you remember about me?", "Back to talking"];
            } else if (chatRes.surface) {
              setBus((b) => ({ ...b, activeSurface: chatRes.surface as ActiveSurface }));
              setState((s) => ({ ...s, phase: "active" }));
            }

            setState((s) => ({ ...s, agentLine: reply, agentState: "thinking", speechProgress: 0, chips: nextChips }));
            speakTextWithMave(
              reply,
              () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
              (lvl) => {
                levels.current.agent = lvl;
              },
              () => setState((s) => ({ ...s, agentState: "speaking" })),
              undefined,
              updateProgress,
            );
            return;
          }
          setState((s) => ({ ...s, agentState: "listening" }));
        } catch {
          const fallbackReply = "I'm right here with you. What would you like to explore together?";
          setState((s) => ({ ...s, agentLine: fallbackReply, agentState: "thinking", speechProgress: 0 }));
          speakTextWithMave(
            fallbackReply,
            () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
            (lvl) => {
              levels.current.agent = lvl;
            },
            () => setState((s) => ({ ...s, agentState: "speaking" })),
            undefined,
            updateProgress,
          );
        }
        return;
      }

      stopCurrentSpeech();

      if (room.current?.state === ConnectionState.Connected) {
        if (engine.current === "live3") await sendFish(phrase);
        else await room.current.localParticipant.sendText(phrase, { topic: "lk.chat" });
      } else {
        // Voice off: route straight through orchestrator pill matcher so buttons always work!
        await apiFetch("/mave/actions", { method: "POST", body: JSON.stringify({ phrase, source: "tap" }) }).catch(() => undefined);
      }
      } finally {
        isSayInFlight = false;
      }
    },
    [apiFetch, sendFish, state.phase, state.chips, state.agentName],
  );
  sayRef.current = say;

  const dispatchAction = useCallback(
    async (opts: { phrase?: string; target?: string; action?: string; payload?: Record<string, unknown> }) => {
      if (opts.target === "surface" && opts.action) {
        setBus((b) => ({ ...b, activeSurface: opts.action as ActiveSurface }));
      } else if (opts.target === "inbox" && opts.action === "open_inbox") {
        setBus((b) => ({ ...b, activeSurface: "inbox_cascade" }));
      } else if (opts.target === "canvas" || (opts.target === "inbox" && opts.action === "open")) {
        setBus((b) => ({ ...b, activeSurface: "made_just_now" }));
      } else if (opts.target === "connect") {
        setBus((b) => ({ ...b, activeSurface: "connectors" }));
      } else if (opts.target === "swarm" && opts.action === "stop") {
        const runId = (opts.payload?.run_id as string) || "";
        if (runId) {
          setBus((b) => ({
            ...b,
            runs: b.runs.map((r) => (r.id === runId ? { ...r, status: "cancelled", stage: "Stopped by user" } : r)),
          }));
        }
      }

      try {
        const res = await apiFetch("/mave/actions", {
          method: "POST",
          body: JSON.stringify({ ...opts, source: "tap" }),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.reply) {
            setState((s) => ({ ...s, agentLine: data.reply, agentState: "thinking", speechProgress: 0 }));
            speakTextWithMave(
              data.reply,
              () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
              (lvl) => {
                levels.current.agent = lvl;
              },
              () => setState((s) => ({ ...s, agentState: "speaking" })),
              undefined,
              (progress, durationMs) => setState((s) => ({ ...s, speechProgress: progress, speechDurationMs: durationMs })),
            );
          }
          if (data.target === "surface" && data.action) {
            setBus((b) => ({ ...b, activeSurface: data.action as ActiveSurface }));
          } else if (data.target === "inbox" && (data.action === "open_inbox" || data.surface === "inbox_cascade")) {
            setBus((b) => ({ ...b, activeSurface: "inbox_cascade" }));
          } else if (data.target === "canvas" || (data.target === "inbox" && data.action === "open") || data.surface === "made_just_now") {
            setBus((b) => ({ ...b, activeSurface: "made_just_now" }));
          }
          return data;
        }
        return null;
      } catch {
        return null;
      }
    },
    [apiFetch],
  );

  const setSurface = useCallback(
    (surface: ActiveSurface) => {
      setBus((b) => ({ ...b, activeSurface: surface }));
      void dispatchAction({ target: "surface", action: surface });
    },
    [dispatchAction],
  );

  const respondApproval = useCallback(
    async (actionId: string, choice: string) => {
      setBus((b) => (b.pendingAction?.id === actionId ? { ...b, pendingAction: null } : b));
      await apiFetch(`/mave/approvals/${actionId}/respond`, {
        method: "POST",
        body: JSON.stringify({ choice }),
      }).catch(() => undefined);
    },
    [apiFetch],
  );

  const undo = useCallback(
    async (undoId?: string) => {
      setBus((b) => ({ ...b, undoToast: null }));
      await apiFetch("/mave/undo", { method: "POST", body: JSON.stringify({ undo_id: undoId }) }).catch(() => undefined);
    },
    [apiFetch],
  );

  const addMemory = useCallback(
    async (category: MemoryCategory, summary: string, detail = "") => {
      await apiFetch("/mave/memories", {
        method: "POST",
        body: JSON.stringify({ category, summary, detail, source: "manual" }),
      }).catch(() => undefined);
    },
    [apiFetch],
  );

  const requestForgetMemory = useCallback(
    async (memoryId: string) => {
      await apiFetch("/mave/memories/forget", {
        method: "POST",
        body: JSON.stringify({ memory_id: memoryId, confirmed: false }),
      }).catch(() => undefined);
    },
    [apiFetch],
  );

  const updateConnector = useCallback(
    async (slug: string, patch: { policy?: ConnectorPolicy; connected?: boolean }) => {
      await apiFetch(`/mave/connectors/${slug}`, { method: "PATCH", body: JSON.stringify(patch) }).catch(() => undefined);
    },
    [apiFetch],
  );

  const connectConnector = useCallback(
    async (slug: string): Promise<{ ok: boolean; redirect_url?: string; message?: string }> => {
      try {
        const res = await apiFetch(`/mave/connectors/${slug}/connect`, { method: "POST" });
        return (await res.json()) as { ok: boolean; redirect_url?: string; message?: string };
      } catch {
        return { ok: false, message: "Orchestrator unreachable" };
      }
    },
    [apiFetch],
  );

  const updateVoice = useCallback(
    async (patch: { voiceKey?: string; voiceGender?: "male" | "female"; personaGender?: "male" | "female"; speed?: number; temperature?: number; styleNote?: string }) => {
      const nextKey = patch.voiceKey ?? activeMaveVoiceKey;
      const inferredGender: "male" | "female" =
        patch.personaGender ??
        patch.voiceGender ??
        (nextKey.includes("male") && !nextKey.includes("female") ? "male" : patch.voiceKey ? "female" : activeMaveVoiceGender);
      activeMaveVoiceKey = nextKey;
      activeMaveVoiceGender = inferredGender;
      if (typeof patch.speed === "number") activeMaveVoiceSpeed = patch.speed;

      setBus((b) => ({
        ...b,
        profile: {
          ...b.profile,
          voiceGender: inferredGender,
          personaGender: inferredGender,
        },
        voice: {
          ...b.voice,
          ...patch,
          voiceGender: inferredGender,
          personaGender: inferredGender,
        },
      }));
      setState((s) => ({
        ...s,
        voice: nextKey,
        voiceGender: inferredGender,
        personaGender: inferredGender,
      }));
      await apiFetch("/mave/voices", {
        method: "PATCH",
        body: JSON.stringify({ ...patch, voiceGender: inferredGender, personaGender: inferredGender }),
      }).catch(() => undefined);
    },
    [apiFetch],
  );

  const startRun = useCallback(
    async (label: string, details = "") => {
      sound.tap();
      try {
        const res = await apiFetch("/mave/runs", {
          method: "POST",
          body: JSON.stringify({ label, details }),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.run) {
            setBus((b) => ({
              ...b,
              runs: [data.run, ...b.runs.filter((r) => r.id !== data.run.id)],
            }));
          }
        }
      } catch {}
    },
    [apiFetch],
  );

  const stopRun = useCallback(
    async (runId: string) => {
      sound.tap();
      setBus((b) => ({
        ...b,
        runs: b.runs.map((r) => (r.id === runId ? { ...r, status: "cancelled", stage: "Stopped by user" } : r)),
      }));
      try {
        const res = await apiFetch(`/mave/runs/${runId}/stop`, { method: "POST" });
        if (res.ok) {
          const data = await res.json();
          if (data.reply) {
            setState((s) => ({ ...s, agentLine: data.reply, agentState: "thinking", speechProgress: 0 }));
            speakTextWithMave(
              data.reply,
              () => setState((s) => ({ ...s, agentState: "listening", speechProgress: 1 })),
              (lvl) => {
                levels.current.agent = lvl;
              },
              () => setState((s) => ({ ...s, agentState: "speaking" })),
              undefined,
              (progress, durationMs) => setState((s) => ({ ...s, speechProgress: progress, speechDurationMs: durationMs })),
            );
          }
        }
      } catch {}
    },
    [apiFetch],
  );

  const clearDoneRuns = useCallback(async () => {
    sound.tap();
    setBus((b) => ({
      ...b,
      runs: b.runs.filter((r) => r.status === "running" || r.status === "waiting"),
    }));
    await apiFetch("/mave/runs/clear-done", { method: "POST" }).catch(() => undefined);
  }, [apiFetch]);

  const deleteRun = useCallback(
    async (runId: string) => {
      sound.tap();
      setBus((b) => ({
        ...b,
        runs: b.runs.filter((r) => r.id !== runId),
      }));
      await apiFetch(`/mave/runs/${runId}`, { method: "DELETE" }).catch(() => undefined);
    },
    [apiFetch],
  );

  const revokeCua = useCallback(async () => {
    // Also trigger local Electron kill switch if running inside Desktop app.
    try {
      const winObj = window as unknown as { mave?: { cua?: { revokeAll?: () => Promise<void> } }; os1?: { cua?: { revokeAll?: () => Promise<void> } } };
      const maveClient = winObj.mave || winObj.os1;
      await maveClient?.cua?.revokeAll?.();
    } catch {
      /* ignore */
    }
    await apiFetch("/mave/your-computer/revoke", { method: "POST" }).catch(() => undefined);
  }, [apiFetch]);

  const fetchVncSession = useCallback(async () => {
    const res = await apiFetch("/mave/her-computer/vnc-session", { method: "POST" });
    if (!res.ok) throw new Error(`VNC session failed (${res.status})`);
    return (await res.json()) as { wsPath: string; password: string; readOnlyDefault: boolean; resolution: string };
  }, [apiFetch]);

  const disconnect = useCallback(async () => {
    events.current?.close();
    await room.current?.disconnect();
    room.current = null;
    setState(INITIAL);
  }, []);

  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const r = room.current;
      if (r) {
        let agent = 0;
        r.remoteParticipants.forEach((p) => (agent = Math.max(agent, p.audioLevel)));
        levels.current = { agent, user: r.localParticipant.audioLevel };
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      void room.current?.disconnect();
    };
  }, []);

  return {
    state,
    setState,
    bus,
    setBus,
    levels,
    connect,
    cleanAndRetry,
    say,
    disconnect,
    dispatchAction,
    setSurface,
    respondApproval,
    undo,
    addMemory,
    requestForgetMemory,
    updateConnector,
    connectConnector,
    updateVoice,
    startRun,
    stopRun,
    clearDoneRuns,
    deleteRun,
    revokeCua,
    fetchVncSession,
  };
}

// Backward-compatibility aliases
export const useOs1 = useMave;
export const resolveSamanthaVoice = resolveMaveVoice;
export const speakTextWithSamantha = speakTextWithMave;
export type { MaveState as Os1State, MaveConfig as Os1Config, MaveBusState as Os1BusState };
