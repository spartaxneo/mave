import { type FormEvent, useEffect, useRef, useState } from "react";
import { InfinityLoader } from "../components/InfinityLoader";
import { Presence, type PresenceState } from "../components/Presence";
import { SayChips } from "../components/SayChips";
import { SpokenLyricsView } from "../components/SpokenLyricsView";
import { sound } from "../sound";
import type { MaveConfig } from "../types";
import type { AgentState, MaveState, WorkItem } from "../useMave";

type Levels = { current: { agent: number; user: number } };

export function presenceFor(agent: AgentState, phase: MaveState["phase"], work: WorkItem[]): PresenceState {
  if (phase === "asleep") return "asleep";
  if (agent === "speaking") return "speaking";
  if (agent === "thinking") return "thinking";
  // In direct conversation or onboarding, prioritize listening to the user over background tasks
  if (phase === "active" || phase === "naming" || phase === "operator_welcome" || phase.startsWith("operator_q")) return "listening";
  if (work.some((w) => w.status === "running")) return "working";
  return "listening";
}

function levelGetter(levels: Levels, presence: PresenceState) {
  return () => (presence === "speaking" ? levels.current.agent : levels.current.user);
}

/* ------------------------------------------------------------------ preflight */

/** Before the scene starts: the name to greet, then the mic permission prompt. */
export function Preflight({
  config,
  onBegin,
  busy,
  error,
  onCleanAndRetry,
}: {
  config?: MaveConfig;
  onBegin: (name: string, storageDir?: string) => void;
  busy: boolean;
  error?: string;
  installerStatus?: string;
  installerPercent?: number;
  installerMessage?: string;
  installerReady?: boolean;
  onCleanAndRetry?: () => Promise<void> | void;
}) {
  const [name, setName] = useState("");
  const [storageDir, setStorageDir] = useState("~/.mave");
  const [dirNotice, setDirNotice] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const micNoticeRef = useRef<HTMLParagraphElement>(null);
  const canProceed = !busy;

  // Keep the microphone permission notice on a single auto-fitted line at every viewport width
  useEffect(() => {
    const el = micNoticeRef.current;
    if (!el) return;
    const fitNotice = () => {
      el.style.fontSize = "11px";
      let size = 11;
      while (el.scrollWidth > el.clientWidth && size > 6.5) {
        size -= 0.25;
        el.style.fontSize = `${size}px`;
      }
    };
    fitNotice();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(fitNotice) : null;
    if (observer && el.parentElement) observer.observe(el.parentElement);
    window.addEventListener("resize", fitNotice);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", fitNotice);
    };
  }, []);

  const getApiBase = () => {
    if (config?.orchestratorUrl) return config.orchestratorUrl.replace(/\/$/, "");
    return typeof window !== "undefined" && window.location.origin && !window.location.origin.startsWith("file://")
      ? window.location.origin
      : "http://127.0.0.1:9000";
  };

  const authHeaders = (): Record<string, string> =>
    config?.clientToken ? { Authorization: `Bearer ${config.clientToken}` } : {};

  const handleChooseFolder = async () => {
    setDirNotice(null);
    try {
      const res = await fetch(`${getApiBase()}/mave/installer/choose-directory`, {
        method: "POST",
        headers: authHeaders(),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.ok && data.path) {
          setStorageDir(data.path);
          return;
        }
        if (data.cancelled) return;
        if (data.error) {
          setDirNotice(data.error);
        }
      }
    } catch {
      setDirNotice("Choose a folder from your computer below.");
    }
    fileInputRef.current?.click();
  };

  const onFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (files && files.length > 0) {
      const file = files[0];
      const path = (file as unknown as { path?: string; webkitRelativePath?: string }).path ||
        (file as unknown as { webkitRelativePath?: string }).webkitRelativePath?.split("/")[0];
      if (path) {
        setStorageDir(path.startsWith("/") ? path : `~/${path}`);
        setDirNotice(null);
      }
    }
  };

  const formatDisplayDir = (dir: string) => {
    if (!dir) return "~/.mave";
    return dir.replace(/^\/Users\/[^/]+/, "~");
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!canProceed) return;
    onBegin(name.trim(), storageDir.trim() || "~/.mave");
  };

  const handleCleanAndRetry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      if (onCleanAndRetry) {
        await onCleanAndRetry();
      } else {
        await fetch(`${getApiBase()}/mave/installer/clean`, { method: "POST", headers: authHeaders() });
        await fetch(`${getApiBase()}/mave/installer/start`, { method: "POST", headers: authHeaders() });
      }
    } finally {
      setRetrying(false);
    }
  };

  return (
    <>
      <form
        onSubmit={submit}
        style={{
          display: "grid",
          justifyItems: "center",
          gap: 24,
          width: "100%",
          maxWidth: 600,
          padding: "clamp(24px, 5vh, 48px) 20px",
          boxSizing: "border-box",
        }}
        className="os1-fade"
      >
        <input
          ref={fileInputRef}
          type="file"
          // @ts-expect-error webkitdirectory standard on desktop browsers
          webkitdirectory="true"
          directory="true"
          style={{ display: "none" }}
          onChange={onFileInputChange}
        />

        <div className="os1-display">MAVE</div>

        <label style={{ display: "grid", justifyItems: "center", gap: 14, width: "100%" }}>
          <span className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            What should it call you?
          </span>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Your first name"
            style={{
              width: "100%",
              maxWidth: 340,
              background: "transparent",
              border: "none",
              borderBottom: "1px solid var(--on-coral-faint)",
              color: "var(--on-coral)",
              font: "200 clamp(24px, 5vw, 34px) var(--font-sans)",
              textAlign: "center",
              padding: "6px 0",
              outline: "none",
            }}
          />
        </label>

        <button
          type="submit"
          disabled={!canProceed}
          style={{
            padding: "11px 28px",
            borderRadius: 999,
            border: "none",
            background: "var(--paper)",
            color: "var(--coral-deep)",
            font: "400 16px var(--font-sans)",
            cursor: canProceed ? "pointer" : "not-allowed",
            opacity: canProceed ? 1 : 0.45,
            transition: "opacity 160ms ease, transform 160ms ease",
            boxShadow: canProceed ? "0 2px 10px rgba(0, 0, 0, 0.08)" : "none",
            marginTop: 6,
          }}
        >
          {busy ? "Starting…" : "Begin"}
        </button>

        {error && (
          <div
            style={{
              padding: "16px 22px",
              background: "rgba(0, 0, 0, 0.22)",
              border: "1px solid rgba(255, 255, 255, 0.22)",
              borderRadius: 14,
              color: "var(--paper)",
              fontSize: 13,
              maxWidth: 440,
              width: "100%",
              textAlign: "center",
              lineHeight: 1.45,
              boxShadow: "0 4px 18px rgba(0, 0, 0, 0.12)",
              marginTop: 4,
            }}
          >
            <div style={{ fontWeight: 500, fontSize: 14, marginBottom: 6, color: "var(--paper)" }}>System Notice</div>
            <div style={{ opacity: 0.95, wordBreak: "break-word" }}>{error}</div>
            <div style={{ display: "flex", gap: 10, justifyContent: "center", marginTop: 12 }}>
              <button
                type="button"
                disabled={retrying}
                onClick={() => void handleCleanAndRetry()}
                style={{
                  fontSize: 12,
                  padding: "6px 18px",
                  borderRadius: 999,
                  background: "var(--paper)",
                  color: "var(--coral-deep)",
                  border: "none",
                  fontWeight: 500,
                  cursor: retrying ? "not-allowed" : "pointer",
                  opacity: retrying ? 0.65 : 1,
                  boxShadow: "0 2px 6px rgba(0, 0, 0, 0.12)",
                }}
              >
                {retrying ? "Retrying…" : "Clean Caches & Retry"}
              </button>
            </div>
          </div>
        )}
      </form>

      <div
        className="os1-corner-bc"
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: 7,
          bottom: "clamp(20px, 3.8vh, 38px)",
          padding: "0 16px",
          width: "100%",
          boxSizing: "border-box",
          zIndex: 30,
          pointerEvents: "auto",
        }}
      >
        <div
          className="os1-label"
          style={{
            fontSize: 11,
            color: "var(--on-coral-dim)",
            textAlign: "center",
            letterSpacing: "0.06em",
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 5,
            flexWrap: "wrap",
            maxWidth: "100%",
          }}
        >
          <span>MAVE will be installed in</span>
          <button
            type="button"
            onClick={() => void handleChooseFolder()}
            title="Click to select folder in Finder"
            style={{
              background: "transparent",
              border: "none",
              padding: "0 2px",
              color: "var(--paper)",
              font: "400 11px var(--font-mono)",
              textDecoration: "underline",
              textUnderlineOffset: "3px",
              cursor: "pointer",
              letterSpacing: "0.02em",
              transition: "opacity 120ms ease",
              maxWidth: "min(280px, 70vw)",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.opacity = "0.75";
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.opacity = "1";
            }}
          >
            "{formatDisplayDir(storageDir)}"
          </button>
        </div>

        {dirNotice && (
          <div style={{ fontSize: 11, color: "var(--paper)", opacity: 0.88 }}>{dirNotice}</div>
        )}

        <p
          ref={micNoticeRef}
          className="os1-label"
          style={{
            fontSize: 11,
            color: "var(--on-coral-dim)",
            textAlign: "center",
            letterSpacing: "0.06em",
            whiteSpace: "nowrap",
            margin: 0,
            width: "100%",
            maxWidth: "100%",
            lineHeight: 1.25,
          }}
        >
          MAVE listens through your microphone. You'll be asked to allow it.
        </p>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ 01 boot */

const MIN_BOOT_DWELL_MS = 6000;

export function Boot({
  levels,
  installerStatus,
  installerPercent,
  installerEtaSeconds,
  bootStartedAt,
  error,
  onCleanAndRetry,
}: {
  levels: Levels;
  installerStatus?: string;
  installerPercent?: number;
  installerComponent?: string;
  installerComponentLabel?: string;
  installerMessage?: string;
  installerEtaSeconds?: number | null;
  bootStartedAt?: number;
  error?: string;
  onCleanAndRetry?: () => Promise<void> | void;
}) {
  const [retrying, setRetrying] = useState(false);
  const mountTimeRef = useRef<number>(bootStartedAt || Date.now());
  const [dwellElapsedMs, setDwellElapsedMs] = useState<number>(() =>
    Math.max(0, Date.now() - (bootStartedAt || mountTimeRef.current)),
  );
  const [displayEta, setDisplayEta] = useState<number | null>(
    typeof installerEtaSeconds === "number" ? installerEtaSeconds : null,
  );

  useEffect(() => {
    if (bootStartedAt && bootStartedAt > 0) {
      mountTimeRef.current = bootStartedAt;
    }
  }, [bootStartedAt]);

  useEffect(() => {
    let timer = 0;
    const tick = () => {
      const elapsed = Math.max(0, Date.now() - mountTimeRef.current);
      setDwellElapsedMs(elapsed);
      if (elapsed < MIN_BOOT_DWELL_MS + 1000) {
        timer = window.setTimeout(tick, 80);
      }
    };
    tick();
    return () => {
      if (timer) window.clearTimeout(timer);
    };
  }, [bootStartedAt]);

  useEffect(() => {
    if (typeof installerEtaSeconds === "number") {
      setDisplayEta(installerEtaSeconds);
    } else if (installerStatus === "ready" || (installerPercent != null && installerPercent >= 100)) {
      setDisplayEta(0);
    }
  }, [installerEtaSeconds, installerStatus, installerPercent]);

  useEffect(() => {
    if (displayEta === null || displayEta <= 0) return;
    const id = window.setInterval(() => {
      setDisplayEta((prev) => (prev !== null && prev > 1 ? prev - 1 : prev));
    }, 1000);
    return () => window.clearInterval(id);
  }, [displayEta]);

  const minHoldRemainingSec = Math.max(0, Math.ceil((MIN_BOOT_DWELL_MS - dwellElapsedMs) / 1000));
  const effectiveEta =
    error
      ? null
      : displayEta === null
        ? minHoldRemainingSec > 0
          ? minHoldRemainingSec
          : null
        : Math.max(displayEta, minHoldRemainingSec);

  const formatEta = (sec: number | null) => {
    if (sec === null) return "Preparing…";
    if (sec <= 1 && dwellElapsedMs >= MIN_BOOT_DWELL_MS - 1200) return "Almost ready…";
    if (sec <= 0) return "Almost ready…";
    if (sec < 60) return `Estimated time: ~${sec}s`;
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `Estimated time: ~${m}m ${s}s`;
  };

  const isComplete = installerStatus === "ready" || (installerPercent != null && installerPercent >= 100);
  const backendFraction = error
    ? 0.08
    : isComplete
      ? 1
      : Math.max(0.06, Math.min(0.99, (installerPercent ?? 6) / 100));
  // Smoothly pace progress over the 6s minimum dwell when models are already warm locally
  const dwellCap = Math.min(1, 0.08 + 0.92 * (dwellElapsedMs / MIN_BOOT_DWELL_MS));
  const fraction = error
    ? 0.08
    : dwellElapsedMs < MIN_BOOT_DWELL_MS
      ? Math.max(0.06, Math.min(backendFraction, dwellCap))
      : backendFraction;

  const handleRetry = async () => {
    if (!onCleanAndRetry || retrying) return;
    setRetrying(true);
    try {
      await onCleanAndRetry();
    } finally {
      setRetrying(false);
    }
  };

  return (
    <>
      <div className="os1-corner-tl" style={{ display: "flex", alignItems: "baseline", gap: 14, color: "var(--on-coral)" }}>
        <span style={{ font: "200 clamp(22px, 4vw, 30px) var(--font-sans)" }}>MAVE</span>
      </div>
      <div className="os1-screen-center os1-fade" style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 20 }}>
        <Presence state="thinking" getLevel={() => levels.current.agent * 0.35} size={360} />
        <Progress fraction={fraction} />
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
          <span className="os1-label" style={{ fontSize: 11, letterSpacing: "0.14em" }}>
            Initializing your MAVE
          </span>
          {!error && (
            <span
              className="os1-label"
              style={{
                fontSize: 10,
                letterSpacing: "0.10em",
                color: "var(--on-coral-dim)",
                opacity: 0.85,
              }}
            >
              {formatEta(effectiveEta)}
            </span>
          )}
        </div>

        {error && (
          <div
            className="os1-fade"
            style={{
              padding: "16px 24px",
              background: "rgba(0, 0, 0, 0.22)",
              border: "1px solid rgba(255, 255, 255, 0.22)",
              borderRadius: 14,
              color: "var(--paper)",
              maxWidth: 460,
              width: "100%",
              textAlign: "center",
              lineHeight: 1.45,
              boxShadow: "0 4px 18px rgba(0, 0, 0, 0.16)",
              marginTop: 10,
            }}
          >
            <div style={{ fontWeight: 500, fontSize: 14, marginBottom: 6, color: "var(--paper)" }}>System Notice</div>
            <div style={{ fontSize: 13, opacity: 0.95, wordBreak: "break-word" }}>{error}</div>
            {onCleanAndRetry && (
              <div style={{ display: "flex", gap: 10, justifyContent: "center", marginTop: 12 }}>
                <button
                  type="button"
                  disabled={retrying}
                  onClick={() => void handleRetry()}
                  style={{
                    fontSize: 12,
                    padding: "6px 18px",
                    borderRadius: 999,
                    background: "var(--paper)",
                    color: "var(--coral-deep)",
                    border: "none",
                    fontWeight: 500,
                    cursor: retrying ? "not-allowed" : "pointer",
                    opacity: retrying ? 0.65 : 1,
                    boxShadow: "0 2px 6px rgba(0, 0, 0, 0.12)",
                  }}
                >
                  {retrying ? "Retrying…" : "Clean Caches & Retry"}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}

function Progress({ fraction, animate = false, seconds = 6 }: { fraction: number; animate?: boolean; seconds?: number }) {
  const [f, setF] = useState(fraction);
  useEffect(() => {
    setF(fraction);
    if (!animate) return;
    const started = performance.now();
    let frame = 0;
    const tick = (t: number) => {
      setF(Math.min(1, fraction + ((t - started) / (seconds * 1000)) * (1 - fraction)));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [animate, fraction, seconds]);

  const pct = Math.max(4, Math.min(100, Math.round(f * 1000) / 10));
  return (
    <div style={{ width: "min(240px, 78vw)", height: 1, background: "var(--on-coral-faint)", position: "relative", overflow: "visible" }}>
      <div
        style={{
          position: "absolute",
          left: 0,
          width: `${pct}%`,
          background: "var(--paper)",
          boxShadow: "0 0 8px rgba(255,253,249,0.8)",
          height: 2,
          top: -0.5,
          transition: animate ? undefined : "width 480ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      />
    </div>
  );
}

/* ------------------------------------------------------------------ 02 setup */

const SETUP_STEP: Partial<Record<MaveState["phase"], number>> = {
  operator_welcome: 1,
  operator_q1: 2,
  operator_q1_hesitance: 2,
  operator_q2: 3,
  operator_q3: 4,
};

export function Setup({ state, levels, onSay }: { state: MaveState; levels: Levels; onSay: (p: string) => void }) {
  const step = SETUP_STEP[state.phase] ?? 1;
  const presence: PresenceState =
    state.agentState === "speaking" ? "speaking" : state.agentState === "thinking" ? "thinking" : "listening";
  return (
    <>
      <div className="os1-corner-tl" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        {[1, 2, 3, 4, 5].map((i) => (
          <span
            key={i}
            style={{ width: "clamp(16px, 3.5vw, 28px)", height: 2, background: i <= step ? "var(--paper)" : "var(--on-coral-faint)" }}
          />
        ))}
        <span className="os1-label" style={{ fontSize: 11, marginLeft: 10, color: "var(--on-coral)" }}>
          Setup {step} / 5
        </span>
      </div>
      <div className="os1-screen-center">
        <Presence state={presence} getLevel={levelGetter(levels, presence)} size={320} />
        <SpokenLyricsView
          text={state.agentLine}
          isSpeaking={state.agentState === "speaking"}
          speechProgress={state.speechProgress}
          speechDurationMs={state.speechDurationMs}
        />
        <div className="os1-heard" style={{ minHeight: 22 }}>
          {state.userLine && `“${state.userLine}”`}
        </div>
        <SayChips chips={state.chips} onSay={onSay} />
      </div>
      <div className="os1-label os1-corner-bc" style={{ fontSize: 11 }}>
        {state.agentState === "speaking"
          ? (state.phase.startsWith("operator_") ? "● Operator is speaking" : `● ${state.agentName || "MAVE"} is speaking`)
          : state.speechWarning
            ? `● ${state.speechWarning}`
            : state.micActive === false
              ? "● Connecting mic — speak or tap an option"
              : "● Listening — just speak"}
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ 03 waking */

export function Waking({ levels }: { levels: Levels }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [webglFailed, setWebglFailed] = useState(false);

  useEffect(() => {
    sound.wake();
    const canvas = canvasRef.current;
    if (!canvas) return;
    let loader: InfinityLoader | null = null;
    try {
      // ~5.5 s continuous helix → breathing ring morph, matching the ~6 s server initiation window.
      loader = new InfinityLoader(canvas, {
        mode: "waking",
        fixedSize: 340,
        onError: () => setWebglFailed(true),
      });
      loader.start();
      loader.triggerTransition();
    } catch {
      setWebglFailed(true);
    }
    return () => {
      loader?.destroy();
    };
  }, []);

  return (
    <>
      <div className="os1-corner-tl" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        {[1, 2, 3, 4, 5].map((i) => (
          <span
            key={i}
            style={{ width: "clamp(16px, 3.5vw, 28px)", height: 2, background: "var(--paper)" }}
          />
        ))}
        <span className="os1-label" style={{ fontSize: 11, marginLeft: 10, color: "var(--on-coral)" }}>
          Setup 5 / 5
        </span>
      </div>
      <div className="os1-screen-center os1-fade">
        {webglFailed ? (
          <Presence state="thinking" getLevel={() => levels.current.agent} size={340} />
        ) : (
          <canvas
            ref={canvasRef}
            aria-label="Initiating MAVE"
            style={{
              width: "min(340px, 85vw)",
              height: "min(340px, 85vw)",
              display: "block",
              marginTop: -28,
              marginBottom: -28,
            }}
          />
        )}
        <Progress fraction={0.1} animate />
        <p className="os1-lead" style={{ textAlign: "center", margin: 0, color: "var(--on-coral)" }}>
          Please wait while your operating system
          <br />
          becomes someone.
        </p>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ 04 conversation */

export function Conversation({
  state,
  levels,
  onSay,
  onOpenSwarm,
}: {
  state: MaveState;
  levels: Levels;
  onSay: (p: string) => void;
  onOpenSwarm?: () => void;
}) {
  const presence = presenceFor(state.agentState, state.phase, state.work);
  const running = state.work.filter((w) => w.status === "running" || w.status === "waiting").length;
  const [clock, setClock] = useState(() => new Date());

  useEffect(() => {
    const id = setInterval(() => setClock(new Date()), 15_000);
    return () => clearInterval(id);
  }, []);

  const statusWord = { asleep: "Asleep", listening: "Listening", thinking: "Thinking", speaking: "Speaking", working: "Working" }[
    presence
  ];

  return (
    <>
      <div className="os1-label os1-corner-tl" style={{ display: "flex", gap: 10, alignItems: "center" }}>
        <span style={{ width: 7, height: 7, borderRadius: "50%", background: "var(--paper)", flexShrink: 0 }} />
        <span style={{ color: "var(--on-coral)" }}>{state.agentName || "MAVE"}</span>
        <span>{statusWord}</span>
      </div>
      <div className="os1-label os1-corner-tr">
        {clock.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}
      </div>
      <div className="os1-screen-center">
        <Presence state={presence} getLevel={levelGetter(levels, presence)} size={360} />
        <div className="os1-heard" style={{ minHeight: 22 }}>
          {state.userLine && `You — “${state.userLine}”`}
        </div>
        <SpokenLyricsView
          text={state.agentLine}
          isSpeaking={state.agentState === "speaking"}
          speechProgress={state.speechProgress}
          speechDurationMs={state.speechDurationMs}
        />
        <SayChips chips={state.chips} onSay={onSay} />
      </div>
      {running > 0 && (
        <button
          type="button"
          onClick={() => onOpenSwarm?.()}
          className="os1-label os1-corner-bl"
          style={{
            display: "flex",
            gap: 10,
            alignItems: "center",
            background: "transparent",
            border: "none",
            padding: 0,
            cursor: onOpenSwarm ? "pointer" : "default",
          }}
        >
          <span
            style={{
              width: 14,
              height: 14,
              borderRadius: "50%",
              border: "1.5px solid var(--on-coral-faint)",
              borderTopColor: "var(--paper)",
              flexShrink: 0,
            }}
          />
          {running} {running === 1 ? "thing" : "things"} in background
        </button>
      )}
      {state.speechWarning && (
        <div className="os1-label os1-corner-bc" style={{ fontSize: 10, pointerEvents: "none" }}>
          ● {state.speechWarning}
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ 05 naming */

export function Naming({ state, onSay }: { state: MaveState; onSay: (p: string) => void }) {
  const showChips = state.chips.length > 1;
  const primaryLabel = state.chips[0] || "Continue";

  return (
    <div className="os1-screen-center os1-fade" style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 16 }}>
      {state.userLine && (
        <div className="os1-lead" style={{ color: "var(--on-coral-dim)", fontSize: "clamp(18px, 4vw, 26px)" }}>
          “{state.userLine}”
        </div>
      )}
      <div
        style={{
          font: "200 clamp(54px, 14vw, 140px)/1 var(--font-sans)",
          color: "var(--paper)",
          letterSpacing: "-0.02em",
          textAlign: "center",
          userSelect: "none",
        }}
      >
        {state.agentName || "MAVE"}
      </div>
      {state.agentLine && (
        <div className="os1-lead" style={{ maxWidth: 520, color: "var(--on-coral-dim)", marginTop: 4 }}>
          {state.agentLine}
        </div>
      )}

      <div style={{ marginTop: "clamp(20px, 4.5vh, 40px)" }}>
        {showChips ? (
          <SayChips chips={state.chips} onSay={onSay} />
        ) : (
          <button
            type="button"
            onClick={() => onSay(primaryLabel)}
            style={{
              padding: "12px 36px",
              borderRadius: 999,
              border: "none",
              background: "var(--paper)",
              color: "var(--coral-deep)",
              font: "400 16px/1 var(--font-sans)",
              cursor: "pointer",
              boxShadow: "0 2px 12px rgba(0, 0, 0, 0.08)",
              transition: "transform 140ms ease, opacity 140ms ease",
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.transform = "scale(1.04)";
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.transform = "scale(1)";
            }}
          >
            {primaryLabel}
          </button>
        )}
      </div>
    </div>
  );
}
