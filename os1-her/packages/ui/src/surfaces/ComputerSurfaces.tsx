import { useCallback, useEffect, useRef, useState } from "react";
import type { CuaState, HerComputerState, MaveConfig } from "../types";
import { getActiveOrchestratorUrl, speakTextWithMave } from "../useMave";

function apiBase(config?: MaveConfig): string {
  return (config?.orchestratorUrl || getActiveOrchestratorUrl()).replace(/\/$/, "");
}

function authHeaders(config?: MaveConfig, withJson = false): Record<string, string> {
  return {
    ...(withJson ? { "Content-Type": "application/json" } : {}),
    ...(config?.clientToken ? { Authorization: `Bearer ${config.clientToken}` } : {}),
  };
}

function withAuthQuery(url: string, config?: MaveConfig): string {
  if (!config?.clientToken) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(config.clientToken)}`;
}

/**
 * Paper 09 — Computer use on YOUR machine (embedded Cua Driver in bounded mode + instant kill switch).
 */
export function YourComputerSurface({
  cua,
  config,
  onRevoke,
  onBack,
}: {
  cua: CuaState;
  config?: MaveConfig;
  onRevoke: () => void;
  onBack: () => void;
}) {
  const isPreview = typeof window !== "undefined" && window.location.hash.includes("preview=");
  const [tab, setTab] = useState<"mac" | "mobile" | "kiri">("mac");
  const [mobileData, setMobileData] = useState<{
    android_devices: any[];
    ios_devices: any[];
    available_avds?: string[];
    available_ios_simulators?: any[];
    has_adb?: boolean;
    has_emulator?: boolean;
  }>({
    android_devices: [],
    ios_devices: [],
    available_avds: [],
    available_ios_simulators: [],
  });
  const [mobileLoading, setMobileLoading] = useState(false);
  const [mobileScreenUrl, setMobileScreenUrl] = useState<string | null>(null);
  const [mobileScreenError, setMobileScreenError] = useState<string | null>(null);
  const [mobileInputText, setMobileInputText] = useState("");
  const [frontmost, setFrontmost] = useState<{ app: string; window: string } | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // Real Mac state
  const [macInfo, setMacInfo] = useState<{
    model?: string;
    chip?: string;
    os_version?: string;
    arch?: string;
    battery?: string;
    resolution?: string;
    hostname?: string;
    user?: string;
    quartz_active?: boolean;
    frontmost?: { app: string; window: string };
  } | null>(null);
  const [macLoading, setMacLoading] = useState(!isPreview);
  const [macInfoError, setMacInfoError] = useState<string | null>(null);
  const [macScreenUrl, setMacScreenUrl] = useState<string | null>(null);
  const [macScreenError, setMacScreenError] = useState<string | null>(null);
  const [macLiveMirror, setMacLiveMirror] = useState(false);
  const [macInputText, setMacInputText] = useState("");
  const [showFence, setShowFence] = useState(false);

  // Mobile connect state
  const [wifiAddress, setWifiAddress] = useState("");
  const [showWifiConnect, setShowWifiConnect] = useState(false);

  // Kiri Container Engine state (Rust-based Docker replacement)
  const [kiriStatus, setKiriStatus] = useState<any>(null);
  const [kiriContainers, setKiriContainers] = useState<any[]>([]);
  const [kiriLoading, setKiriLoading] = useState(false);
  const [kiriError, setKiriError] = useState<string | null>(null);
  const [kiriLogs, setKiriLogs] = useState<string>("Ready. Select a container or run a command to inspect logs.");
  const [kiriRunImage, setKiriRunImage] = useState("alpine");
  const [kiriRunName, setKiriRunName] = useState("");
  const [kiriRunPort, setKiriRunPort] = useState("");
  const [kiriRunCmd, setKiriRunCmd] = useState("");

  const aliveRef = useRef(true);
  const noticeTimerRef = useRef<number | null>(null);
  const timersRef = useRef<number[]>([]);

  const scheduleTimer = (fn: () => void, ms: number) => {
    const id = window.setTimeout(() => {
      timersRef.current = timersRef.current.filter((t) => t !== id);
      if (aliveRef.current) fn();
    }, ms);
    timersRef.current.push(id);
  };

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
      for (const id of timersRef.current) window.clearTimeout(id);
      timersRef.current = [];
    };
  }, []);

  const notify = (msg: string) => {
    setActionNotice(msg);
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = window.setTimeout(() => {
      if (aliveRef.current) setActionNotice(null);
      noticeTimerRef.current = null;
    }, 3000);
  };

  const loadKiriStatus = async () => {
    if (isPreview) return;
    setKiriLoading(true);
    setKiriError(null);
    try {
      const r = await fetch(`${apiBase(config)}/mave/kiri/status`, { headers: authHeaders(config) });
      if (!r.ok) {
        if (aliveRef.current) setKiriError(`Status check failed (${r.status})`);
        return;
      }
      const res = await r.json();
      if (!aliveRef.current) return;
      if (res.ok) {
        setKiriStatus(res);
        setKiriContainers(res.containers || []);
      } else {
        setKiriError(res.error || "Kiri unavailable");
      }
    } catch {
      if (aliveRef.current) setKiriError("Could not reach Kiri runtime.");
    } finally {
      if (aliveRef.current) setKiriLoading(false);
    }
  };

  const runKiriAction = async (action: string, args: Record<string, any> = {}) => {
    try {
      notify(`Kiri ${action}...`);
      const r = await fetch(`${apiBase(config)}/mave/kiri/action`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ action, ...args, arguments: args }),
      });
      const res = await r.json();
      if (!aliveRef.current) return;
      if (r.ok && res.ok) {
        notify(`Kiri ${action} succeeded`);
        if (action === "logs" && res.logs) {
          setKiriLogs(res.logs);
        } else {
          void loadKiriStatus();
        }
      } else {
        notify(`Kiri error: ${res.detail || res.error || "Failed"}`);
      }
    } catch (err: any) {
      notify(`Kiri error: ${err.message}`);
    }
  };

  const loadMacInfo = async () => {
    if (isPreview) return;
    setMacLoading(true);
    try {
      const r = await fetch(`${apiBase(config)}/mave/mac/info`, { headers: authHeaders(config) });
      if (!r.ok) {
        if (aliveRef.current) setMacInfoError(`Mac host info unavailable (${r.status})`);
        return;
      }
      const res = await r.json();
      if (!aliveRef.current) return;
      if (res.ok) {
        setMacInfo(res);
        setMacInfoError(null);
        if (res.frontmost?.app) {
          setFrontmost({ app: res.frontmost.app, window: res.frontmost.window || "" });
        }
      } else {
        setMacInfoError(res.error || "Mac host info unavailable");
      }
    } catch {
      if (aliveRef.current) setMacInfoError("Could not reach Mac automation bridge.");
    } finally {
      if (aliveRef.current) setMacLoading(false);
    }
  };

  const refreshMacScreen = (silent = false) => {
    if (isPreview) return;
    setMacScreenError(null);
    setMacScreenUrl(withAuthQuery(`${apiBase(config)}/mave/mac/screenshot?t=${Date.now()}`, config));
    if (!silent) notify("Real Mac screen refreshed");
  };

  const loadMobileStatus = async () => {
    if (isPreview) return;
    setMobileLoading(true);
    try {
      const r = await fetch(`${apiBase(config)}/mave/mobile/status`, { headers: authHeaders(config) });
      if (!r.ok) return;
      const res = await r.json();
      if (!aliveRef.current) return;
      if (res.ok) {
        setMobileData({
          android_devices: res.android_devices || [],
          ios_devices: res.ios_devices || [],
          available_avds: res.available_avds || [],
          available_ios_simulators: res.available_ios_simulators || [],
          has_adb: res.has_adb,
          has_emulator: res.has_emulator,
        });
      }
    } catch {
      /* transient */
    } finally {
      if (aliveRef.current) setMobileLoading(false);
    }
  };

  const loadFrontmost = async () => {
    if (isPreview) return;
    try {
      const r = await fetch(`${apiBase(config)}/mave/your-computer/call`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ tool: "frontmost", arguments: {}, requireApproval: false }),
      });
      if (!r.ok) return;
      const res = await r.json();
      if (aliveRef.current && res.ok && res.app) {
        setFrontmost({ app: res.app, window: res.window || "" });
      }
    } catch {
      /* ignore */
    }
  };

  const launchEmulator = async (platform: "android" | "ios", name?: string) => {
    try {
      notify(`Launching ${platform === "android" ? "Android" : "iOS"} emulator...`);
      const r = await fetch(`${apiBase(config)}/mave/mobile/launch-emulator`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ platform, name }),
      });
      const res = await r.json();
      if (!aliveRef.current) return;
      if (r.ok && res.ok) {
        notify(res.message || `Emulator ${name || ""} launched!`);
        scheduleTimer(() => void loadMobileStatus(), 3000);
        scheduleTimer(() => void loadMobileStatus(), 7000);
        scheduleTimer(() => void loadMobileStatus(), 12000);
      } else {
        notify(`Emulator error: ${res.detail || res.error || "Failed"}`);
      }
    } catch (err: any) {
      notify(`Failed: ${err.message}`);
    }
  };

  const connectDevice = async (address: string) => {
    try {
      notify(`Connecting to ${address}...`);
      const r = await fetch(`${apiBase(config)}/mave/mobile/connect-device`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ platform: "android", address }),
      });
      const res = await r.json();
      if (!aliveRef.current) return;
      if (r.ok && res.ok) {
        notify(`Connected to ${address}`);
        setWifiAddress("");
        setShowWifiConnect(false);
        void loadMobileStatus();
      } else {
        notify(`Connect failed: ${res.output || res.detail || res.error || "Failed"}`);
      }
    } catch (err: any) {
      notify(`Failed: ${err.message}`);
    }
  };

  useEffect(() => {
    if (isPreview) return;
    void loadFrontmost();
    void loadMacInfo();
    void loadMobileStatus();
    void loadKiriStatus();
    // Preload Real Mac screen capture immediately
    setMacScreenError(null);
    setMacScreenUrl(withAuthQuery(`${apiBase(config)}/mave/mac/screenshot?t=${Date.now()}`, config));

    const interval = window.setInterval(() => {
      void loadMacInfo();
      if (macLiveMirror && tab === "mac") {
        setMacScreenError(null);
        setMacScreenUrl(withAuthQuery(`${apiBase(config)}/mave/mac/screenshot?t=${Date.now()}`, config));
      }
      if (tab === "kiri") {
        void loadKiriStatus();
      }
    }, 3500);
    return () => window.clearInterval(interval);
  }, [macLiveMirror, tab, config?.orchestratorUrl, config?.clientToken]);

  const runMacTool = async (tool: string, args: Record<string, any> = {}) => {
    try {
      notify(`Running ${tool}...`);
      const r = await fetch(`${apiBase(config)}/mave/your-computer/call`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ tool, arguments: args, requireApproval: false }),
      });
      const res = await r.json();
      if (!aliveRef.current) return;
      if (r.ok && res.ok) {
        notify(`Executed ${tool} successfully`);
        void loadFrontmost();
        scheduleTimer(() => refreshMacScreen(true), 600);
      } else {
        notify(`Error: ${res.detail || res.error || "Failed"}`);
      }
    } catch (err: any) {
      notify(`Failed: ${err.message}`);
    }
  };

  const runMobileAction = async (action: string, args: Record<string, any> = {}, deviceId?: string) => {
    try {
      notify(`Mobile ${action}...`);
      const r = await fetch(`${apiBase(config)}/mave/mobile/action`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ action, device_id: deviceId, arguments: args }),
      });
      const res = await r.json();
      if (!aliveRef.current) return;
      if (r.ok && res.ok) {
        notify(`Action ${action} executed`);
        scheduleTimer(() => refreshMobileScreen(deviceId, true), 600);
      } else {
        notify(`Mobile action failed: ${res.detail || res.error || "Error"}`);
      }
    } catch (err: any) {
      notify(`Mobile error: ${err.message}`);
    }
  };

  const refreshMobileScreen = (deviceId?: string, silent = false) => {
    if (isPreview) return;
    setMobileScreenError(null);
    const q = deviceId ? `device_id=${encodeURIComponent(deviceId)}&` : "";
    setMobileScreenUrl(withAuthQuery(`${apiBase(config)}/mave/mobile/screenshot?${q}t=${Date.now()}`, config));
    if (!silent) notify("Android screen refreshed");
  };

  return (
    <div className="os1-surface-container">
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            09 · Automation Hub · Mac · Android · iOS · Kiri Containers
          </div>
          <h2 className="os1-surface-title">
            {tab === "mac"
              ? "What I'm doing on your Mac"
              : tab === "mobile"
                ? "Mobile Device Automation (Android & iOS)"
                : "Kiri Container Runtime (Docker Replacement)"}
          </h2>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          {/* Surface Tab Switcher */}
          <div
            style={{
              display: "flex",
              background: "rgba(56, 40, 30, 0.08)",
              borderRadius: 999,
              padding: 3,
            }}
          >
            <button
              type="button"
              onClick={() => setTab("mac")}
              style={{
                padding: "8px 16px",
                borderRadius: 999,
                border: "none",
                background: tab === "mac" ? "var(--paper)" : "transparent",
                color: tab === "mac" ? "var(--coral-deep)" : "var(--on-coral-dim)",
                fontWeight: tab === "mac" ? 600 : 400,
                fontSize: 13,
                cursor: "pointer",
                transition: "all 150ms ease",
              }}
            >
              💻 Mac Automation
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("mobile");
                void loadMobileStatus();
              }}
              style={{
                padding: "8px 16px",
                borderRadius: 999,
                border: "none",
                background: tab === "mobile" ? "var(--paper)" : "transparent",
                color: tab === "mobile" ? "var(--coral-deep)" : "var(--on-coral-dim)",
                fontWeight: tab === "mobile" ? 600 : 400,
                fontSize: 13,
                cursor: "pointer",
                transition: "all 150ms ease",
              }}
            >
              📱 Mobile (Android & iOS)
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("kiri");
                void loadKiriStatus();
              }}
              style={{
                padding: "8px 16px",
                borderRadius: 999,
                border: "none",
                background: tab === "kiri" ? "var(--paper)" : "transparent",
                color: tab === "kiri" ? "var(--coral-deep)" : "var(--on-coral-dim)",
                fontWeight: tab === "kiri" ? 600 : 400,
                fontSize: 13,
                cursor: "pointer",
                transition: "all 150ms ease",
              }}
            >
              📦 Kiri Containers (Docker)
            </button>
          </div>

          <button
            type="button"
            onClick={onRevoke}
            style={{
              padding: "10px 20px",
              borderRadius: 999,
              border: "none",
              background: "var(--crimson)",
              color: "var(--paper)",
              font: "500 13px var(--font-sans)",
              cursor: "pointer",
              boxShadow: "0 8px 24px rgba(168, 39, 60, 0.35)",
            }}
          >
            “Let me drive” · Revoke
          </button>
          <button type="button" className="os1-pill" onClick={onBack}>
            Back to talking
          </button>
        </div>
      </div>

      {actionNotice && (
        <div
          style={{
            position: "fixed",
            bottom: 40,
            left: "50%",
            transform: "translateX(-50%)",
            background: "#1c0e09",
            color: "#6ee7b7",
            padding: "8px 20px",
            borderRadius: 999,
            fontSize: 13,
            boxShadow: "0 10px 30px rgba(0,0,0,0.4)",
            zIndex: 9999,
          }}
        >
          ● {actionNotice}
        </div>
      )}

      {tab === "mac" ? (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 380px), 1fr))", gap: 20, minHeight: 0 }}>
          {/* Real Mac Control & Target Deck */}
          <div className="os1-paper-card os1-scroll" style={{ padding: 24, display: "grid", gap: 14, alignContent: "start", maxHeight: "calc(100vh - 220px)", overflowY: "auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                Real Mac Workstation & Target
              </span>
              <span className="os1-mono" style={{ fontSize: 11, color: "var(--teal)" }}>
                ● Native macOS Quartz / System Events
              </span>
            </div>

            {/* Real Mac Hardware & OS Diagnostics Badge */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 14,
                background: "rgba(56, 40, 30, 0.04)",
                border: "1px solid rgba(56, 40, 30, 0.12)",
                display: "grid",
                gap: 8,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
                <div style={{ fontSize: 11, color: "var(--coral-deep)", fontWeight: 700, letterSpacing: "0.04em" }}>
                  💻 REAL APPLE MACINTOSH (HOST)
                </div>
                <span
                  className="os1-mono"
                  style={{
                    fontSize: 10,
                    padding: "2px 8px",
                    borderRadius: 999,
                    background: macInfo?.quartz_active ? "rgba(42, 138, 126, 0.15)" : "rgba(56, 40, 30, 0.08)",
                    color: macInfo?.quartz_active ? "var(--teal)" : "var(--ink-dim)",
                  }}
                >
                  {macLoading && !macInfo
                    ? "Checking…"
                    : macInfo?.quartz_active
                      ? "Native Quartz Active"
                      : macInfoError
                        ? "Host Unavailable"
                        : "Accessibility Standby"}
                </span>
              </div>
              {macInfoError && !macInfo ? (
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <div style={{ fontSize: 12, color: "var(--crimson)" }}>{macInfoError}</div>
                  <button type="button" className="os1-pill-ink" style={{ fontSize: 11, padding: "4px 10px" }} onClick={() => void loadMacInfo()}>
                    Retry
                  </button>
                </div>
              ) : (
                <>
                  <div style={{ font: "600 16px var(--font-sans)", color: "var(--ink)" }}>
                    {macInfo?.model || (macLoading ? "Detecting Mac workstation…" : "Local Host")}
                  </div>
                  {macInfo && (
                    <>
                      <div style={{ fontSize: 12, color: "var(--ink-dim)", display: "flex", flexWrap: "wrap", gap: 6 }}>
                        <span>{macInfo.chip || "CPU"} ({macInfo.arch || "native"})</span>
                        <span>•</span>
                        <span>{macInfo.os_version || "macOS"}</span>
                        <span>•</span>
                        <span>🔋 {macInfo.battery || "Power connected"}</span>
                      </div>
                      <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-dim)" }}>
                        🖥️ {macInfo.resolution || "Display"} · {macInfo.hostname || "localhost"} (user: {macInfo.user || "local"})
                      </div>
                    </>
                  )}
                </>
              )}
            </div>

            {/* Frontmost App & Active Window */}
            {frontmost && (
              <div
                style={{
                  padding: "10px 14px",
                  borderRadius: 12,
                  background: "rgba(42, 138, 126, 0.08)",
                  border: "1px solid rgba(42, 138, 126, 0.2)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                }}
              >
                <div>
                  <div style={{ fontSize: 11, color: "var(--teal)", fontWeight: 600 }}>FRONTMOST APPLICATION</div>
                  <div style={{ font: "500 14px var(--font-sans)", color: "var(--ink)" }}>{frontmost.app}</div>
                  {frontmost.window && (
                    <div style={{ fontSize: 12, color: "var(--ink-dim)", maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {frontmost.window}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    void runMacTool("frontmost");
                    void loadMacInfo();
                  }}
                  style={{
                    background: "rgba(0,0,0,0.06)",
                    border: "none",
                    borderRadius: 6,
                    padding: "4px 8px",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  Refresh
                </button>
              </div>
            )}

            {/* Quick Action Buttons for Mac */}
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 2 }}>
              <button
                type="button"
                className="os1-pill-ink"
                style={{ fontSize: 12, padding: "6px 14px" }}
                onClick={() => void runMacTool("open_app", { app: "Safari" })}
              >
                ⚡ Open Safari
              </button>
              <button
                type="button"
                className="os1-pill-ink"
                style={{ fontSize: 12, padding: "6px 14px" }}
                onClick={() => void runMacTool("open_app", { app: "Notes" })}
              >
                ⚡ Open Notes
              </button>
              <button
                type="button"
                className="os1-pill-ink"
                style={{ fontSize: 12, padding: "6px 14px" }}
                onClick={() => void runMacTool("open_app", { app: "Finder" })}
              >
                ⚡ Open Finder
              </button>
              <button
                type="button"
                className="os1-pill-ink"
                style={{ fontSize: 12, padding: "6px 14px", background: "rgba(224,90,71,0.12)", color: "var(--coral-deep)", borderColor: "rgba(224,90,71,0.28)" }}
                onClick={() => refreshMacScreen()}
              >
                📸 Capture Real Mac
              </button>
              <button
                type="button"
                className="os1-pill-ink"
                style={{
                  fontSize: 12,
                  padding: "6px 14px",
                  background: macLiveMirror ? "var(--coral-deep)" : "rgba(0,0,0,0.06)",
                  color: macLiveMirror ? "#fff" : "var(--ink)",
                  borderColor: "transparent",
                }}
                onClick={() => {
                  const next = !macLiveMirror;
                  setMacLiveMirror(next);
                  notify(next ? "Live Mac Mirror enabled (3.5s loop)" : "Live Mac Mirror paused");
                }}
              >
                {macLiveMirror ? "🟢 Live Mirror: ON" : "⚪ Live Mirror: OFF"}
              </button>
            </div>

            {/* Direct Keystroke Typing to Frontmost Mac App */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (macInputText.trim()) {
                  void runMacTool("type_text", { text: macInputText });
                  setMacInputText("");
                }
              }}
              style={{ display: "flex", gap: 8, marginTop: 4 }}
            >
              <input
                type="text"
                className="os1-input-ink"
                placeholder="Type text directly to frontmost Mac app…"
                value={macInputText}
                onChange={(e) => setMacInputText(e.target.value)}
                style={{
                  flex: 1,
                  padding: "8px 12px",
                  borderRadius: 8,
                  border: "1px solid rgba(56,40,30,0.15)",
                  background: "rgba(255,255,255,0.7)",
                  color: "var(--ink)",
                  fontSize: 12,
                  outline: "none",
                }}
              />
              <button
                type="submit"
                style={{
                  padding: "8px 14px",
                  borderRadius: 8,
                  border: "none",
                  background: "var(--coral-deep)",
                  color: "#fff",
                  fontSize: 12,
                  cursor: "pointer",
                }}
              >
                Send
              </button>
            </form>

            {/* Recent Operations Ledger */}
            <div style={{ borderTop: "1px solid rgba(56,40,30,0.08)", paddingTop: 10, marginTop: 4 }}>
              <div className="os1-label" style={{ color: "var(--ink-dim)", marginBottom: 8 }}>
                Recent Operations Ledger
              </div>
              {cua.recentActivity.length === 0 ? (
                <p style={{ margin: "4px 0", color: "var(--ink-dim)", font: "300 13px/1.5 var(--font-sans)" }}>
                  Ready to assist. MAVE executes commands directly on your real Mac using macOS System Events.
                </p>
              ) : (
                cua.recentActivity.slice(0, 4).map((act) => (
                  <div
                    key={act.id}
                    style={{
                      padding: "6px 10px",
                      borderRadius: 8,
                      background: "rgba(56, 40, 30, 0.04)",
                      display: "flex",
                      justifyContent: "space-between",
                      gap: 12,
                      marginBottom: 5,
                    }}
                  >
                    <div>
                      <div style={{ font: "500 12px var(--font-sans)", color: "var(--ink)" }}>{act.title}</div>
                      {act.detail && (
                        <div style={{ font: "300 11px var(--font-sans)", color: "var(--ink-dim)", maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {act.detail}
                        </div>
                      )}
                    </div>
                    <span className="os1-mono" style={{ fontSize: 10, color: "var(--coral)", alignSelf: "center" }}>
                      {act.status}
                    </span>
                  </div>
                ))
              )}
            </div>

            {/* Bounded Safety Fence Collapsible */}
            <div style={{ borderTop: "1px solid rgba(56,40,30,0.08)", paddingTop: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                  Bounded Safety Fence · v{cua.manifest.version}
                </span>
                <button
                  type="button"
                  onClick={() => setShowFence(!showFence)}
                  style={{ background: "transparent", border: "none", fontSize: 11, color: "var(--teal)", cursor: "pointer" }}
                >
                  {showFence ? "▲ Hide Fence" : "▼ Show Policy"}
                </button>
              </div>
              {showFence && (
                <div style={{ marginTop: 8, display: "grid", gap: 8, fontSize: 12 }}>
                  <div>
                    <span className="os1-mono" style={{ color: "var(--teal)" }}>Allowed apps: </span>
                    <span style={{ color: "var(--ink)" }}>{cua.manifest.allowedApps.join(", ")}</span>
                  </div>
                  <div>
                    <span className="os1-mono" style={{ color: "var(--ink-dim)" }}>Allowed folders: </span>
                    <span style={{ color: "var(--ink)" }}>{cua.manifest.allowedPaths.join(" · ")}</span>
                  </div>
                  <div>
                    <span className="os1-mono" style={{ color: "var(--crimson)" }}>Always blocked: </span>
                    <span style={{ color: "var(--ink-dim)" }}>{cua.manifest.blockedApps.join(", ")} · Keychain protected</span>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Right Column: Live Real Mac Display Viewport */}
          <div
            className="os1-studio-card"
            style={{
              padding: 20,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "space-between",
              background: "#140804",
              borderRadius: 20,
              border: "1px solid rgba(255, 253, 249, 0.12)",
              minHeight: 480,
              overflow: "hidden",
            }}
          >
            {/* Viewport Topbar */}
            <div style={{ width: "100%", display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ width: 8, height: 8, borderRadius: "50%", background: macLiveMirror ? "#34d399" : "#6ee7b7", display: "inline-block" }} />
                <span style={{ fontSize: 11, color: "#6ee7b7", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                  REAL MAC SCREEN VIEWPORT
                </span>
                <span style={{ fontSize: 11, color: "rgba(255,253,249,0.4)", fontFamily: "var(--font-mono)" }}>
                  ({macInfo?.resolution ? macInfo.resolution.split("·")[0].trim() : "Retina Framebuffer"})
                </span>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  type="button"
                  onClick={() => refreshMacScreen()}
                  style={{
                    padding: "4px 10px",
                    borderRadius: 6,
                    border: "1px solid rgba(255,255,255,0.15)",
                    background: "rgba(255,255,255,0.06)",
                    color: "rgba(255,255,255,0.85)",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  📸 Capture Screen
                </button>
                <button
                  type="button"
                  onClick={() => setMacLiveMirror(!macLiveMirror)}
                  style={{
                    padding: "4px 10px",
                    borderRadius: 6,
                    border: "none",
                    background: macLiveMirror ? "var(--coral-deep)" : "rgba(255,255,255,0.08)",
                    color: "#fff",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  {macLiveMirror ? "Live: ON" : "Live: OFF"}
                </button>
              </div>
            </div>

            {/* Viewport Screen Image */}
            {macScreenUrl && !macScreenError ? (
              <div style={{ width: "100%", display: "flex", flexDirection: "column", alignItems: "center", flex: 1, justifyContent: "center" }}>
                <img
                  src={macScreenUrl}
                  alt="Real Mac Live Screen"
                  onLoad={() => setMacScreenError(null)}
                  onError={() => setMacScreenError("Mac screen capture unavailable — check Screen Recording permission or orchestrator connection.")}
                  style={{
                    maxHeight: 410,
                    maxWidth: "100%",
                    borderRadius: 12,
                    boxShadow: "0 14px 40px rgba(0,0,0,0.7)",
                    objectFit: "contain",
                    border: "1px solid rgba(255,255,255,0.1)",
                  }}
                />
                <div
                  style={{
                    marginTop: 10,
                    fontSize: 11,
                    color: "rgba(255,253,249,0.6)",
                    fontFamily: "var(--font-mono)",
                    textAlign: "center",
                    display: "flex",
                    gap: 12,
                    flexWrap: "wrap",
                    justifyContent: "center",
                  }}
                >
                  <span>Active: <strong>{frontmost?.app || "Desktop"}</strong></span>
                  {frontmost?.window && <span>• Window: {frontmost.window}</span>}
                  <span>• Native Quartz HID</span>
                </div>
              </div>
            ) : (
              <div style={{ textAlign: "center", color: "rgba(255,253,249,0.65)", fontFamily: "var(--font-mono)", fontSize: 13, margin: "auto", padding: "0 16px" }}>
                <div style={{ fontSize: 36, marginBottom: 12 }}>💻</div>
                <div>{macScreenError ? "Screen Capture Standby" : "Real Mac Screen Mirror"}</div>
                <div style={{ fontSize: 11, marginTop: 6, color: "rgba(255,253,249,0.45)", maxWidth: 340 }}>
                  {macScreenError || "Click \"Capture Screen\" to snapshot your real macOS desktop."}
                </div>
                {macScreenError && (
                  <button
                    type="button"
                    onClick={() => refreshMacScreen()}
                    style={{
                      marginTop: 12,
                      padding: "6px 14px",
                      borderRadius: 999,
                      border: "1px solid rgba(255,255,255,0.22)",
                      background: "rgba(255,255,255,0.08)",
                      color: "#fff",
                      fontSize: 11,
                      cursor: "pointer",
                    }}
                  >
                    Retry Capture
                  </button>
                )}
              </div>
            )}

            <div style={{ width: "100%", textAlign: "center", marginTop: 8, fontSize: 10, color: "rgba(255,253,249,0.3)", fontFamily: "var(--font-mono)" }}>
              Direct CoreGraphics screencapture · Zero cloud hop · 100% On-Device
            </div>
          </div>
        </div>
      ) : tab === "mobile" ? (
        /* Mobile Devices View (Android ADB + iOS Shortcuts) */
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 380px), 1fr))", gap: 20, minHeight: 0 }}>
          {/* Connected Mobile Devices & Connect/Launch Deck */}
          <div className="os1-paper-card os1-scroll" style={{ padding: 24, display: "grid", gap: 16, alignContent: "start", maxHeight: "calc(100vh - 220px)", overflowY: "auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                Connected Mobile Devices & Emulators
              </span>
              <button
                type="button"
                onClick={() => void loadMobileStatus()}
                style={{
                  background: "transparent",
                  border: "none",
                  fontSize: 12,
                  color: "var(--teal)",
                  cursor: "pointer",
                }}
              >
                {mobileLoading ? "Scanning..." : "↻ Scan Devices"}
              </button>
            </div>

            {/* The Question Prompt Card requested by user */}
            <div
              style={{
                padding: "18px 20px",
                borderRadius: 16,
                background: "rgba(224, 90, 71, 0.08)",
                border: "1px solid rgba(224, 90, 71, 0.25)",
                display: "grid",
                gap: 14,
              }}
            >
              <div>
                <div style={{ font: "600 15px/1.4 var(--font-sans)", color: "var(--coral-deep)" }}>
                  Do you want to connect to any of your devices or do you want to launch an emulator?
                </div>
                <div style={{ fontSize: 12, color: "var(--ink-dim)", marginTop: 4, lineHeight: 1.5 }}>
                  Choose whether to connect your real physical phone (Android via USB/Wi-Fi or iPhone via Continuity & Shortcuts) or launch a local emulator on your Mac.
                </div>
              </div>

              {/* Android Options Box */}
              <div style={{ borderTop: "1px solid rgba(56,40,30,0.1)", paddingTop: 10, display: "grid", gap: 8 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: "var(--teal)", letterSpacing: "0.04em" }}>
                  🤖 ANDROID (PHYSICAL DEVICE OR EMULATOR)
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {mobileData.available_avds && mobileData.available_avds.length > 0 ? (
                    mobileData.available_avds.map((avd: string) => (
                      <button
                        key={avd}
                        type="button"
                        className="os1-pill-ink primary"
                        style={{ fontSize: 12, padding: "6px 14px" }}
                        onClick={() => void launchEmulator("android", avd)}
                      >
                        🚀 Launch {avd} Emulator
                      </button>
                    ))
                  ) : (
                    <button
                      type="button"
                      className="os1-pill-ink primary"
                      style={{ fontSize: 12, padding: "6px 14px" }}
                      onClick={() => void launchEmulator("android")}
                    >
                      🚀 Launch Android Emulator
                    </button>
                  )}

                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "6px 14px" }}
                    onClick={() => setShowWifiConnect(!showWifiConnect)}
                  >
                    📱 Connect Physical Android (USB / Wi-Fi)
                  </button>

                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "6px 12px" }}
                    onClick={() => void runMobileAction("open_android_studio")}
                  >
                    🛠️ Open Android Studio
                  </button>
                </div>

                {showWifiConnect && (
                  <div
                    style={{
                      padding: "10px 14px",
                      borderRadius: 10,
                      background: "rgba(255, 255, 255, 0.7)",
                      border: "1px solid rgba(56, 40, 30, 0.12)",
                      display: "grid",
                      gap: 8,
                    }}
                  >
                    <div style={{ fontSize: 12, color: "var(--ink)", lineHeight: 1.5 }}>
                      • <strong>USB:</strong> Plug phone into Mac with <em>USB Debugging</em> enabled. Click <em>"↻ Scan Devices"</em> above.
                    </div>
                    <div style={{ fontSize: 12, color: "var(--ink)", lineHeight: 1.5 }}>
                      • <strong>Wi-Fi ADB:</strong> Connect to phone on same local network:
                    </div>
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (wifiAddress.trim()) void connectDevice(wifiAddress.trim());
                      }}
                      style={{ display: "flex", gap: 6 }}
                    >
                      <input
                        type="text"
                        className="os1-input-ink"
                        placeholder="e.g. 192.168.1.50:5555"
                        value={wifiAddress}
                        onChange={(e) => setWifiAddress(e.target.value)}
                        style={{
                          flex: 1,
                          padding: "6px 10px",
                          fontSize: 12,
                          borderRadius: 6,
                          border: "1px solid rgba(56,40,30,0.2)",
                          background: "#fff",
                          color: "var(--ink)",
                        }}
                      />
                      <button
                        type="submit"
                        className="os1-pill-ink primary"
                        style={{ fontSize: 11, padding: "6px 12px" }}
                      >
                        Connect
                      </button>
                    </form>
                  </div>
                )}
              </div>

              {/* iOS Options Box */}
              <div style={{ borderTop: "1px solid rgba(56,40,30,0.1)", paddingTop: 10, display: "grid", gap: 8 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: "var(--teal)", letterSpacing: "0.04em" }}>
                  🍏 APPLE IOS (PHYSICAL IPHONE OR SIMULATOR)
                  {mobileData.available_ios_simulators && mobileData.available_ios_simulators.length > 0
                    ? ` · ${mobileData.available_ios_simulators.length} SIMULATORS READY`
                    : ""}
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "6px 14px" }}
                    onClick={() => void launchEmulator("ios")}
                  >
                    🚀 Launch iOS Simulator
                  </button>
                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "6px 14px" }}
                    onClick={() => void runMobileAction("open_shortcuts")}
                  >
                    ⚡ Open Apple Shortcuts
                  </button>
                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "6px 14px" }}
                    onClick={() => {
                      void loadMobileStatus();
                      notify("Scanned for connected iOS devices via Continuity");
                    }}
                  >
                    📱 Scan Physical iPhone (Continuity)
                  </button>
                </div>
              </div>
            </div>

            {/* Active Connected Android Device Card(s) */}
            {mobileData.android_devices.length > 0 ? (
              mobileData.android_devices.map((dev) => (
                <div
                  key={dev.id}
                  style={{
                    padding: "16px 18px",
                    borderRadius: 14,
                    background: "rgba(56, 40, 30, 0.04)",
                    border: "1px solid rgba(56, 40, 30, 0.1)",
                    display: "grid",
                    gap: 12,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                    <div>
                      <div style={{ fontSize: 11, color: "var(--teal)", fontWeight: 600 }}>
                        ● {dev.is_emulator ? "ANDROID EMULATOR (VIRTUAL)" : "ANDROID DEVICE (100% REAL ADB)"}
                      </div>
                      <div style={{ font: "500 16px var(--font-sans)", color: "var(--ink)" }}>{dev.model}</div>
                      <div style={{ fontSize: 12, color: "var(--ink-dim)" }}>
                        {dev.os_version} · Battery: {dev.battery}% · {dev.resolution}
                      </div>
                    </div>
                    <span className="os1-pill-ink" style={{ fontSize: 11, padding: "3px 10px" }}>
                      {dev.id}
                    </span>
                  </div>

                  {/* Remote Action Bar */}
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 4 }}>
                    <button
                      type="button"
                      className="os1-pill-ink"
                      style={{ fontSize: 12, padding: "6px 12px" }}
                      onClick={() => void runMobileAction("android_key", { key: "home" }, dev.id)}
                    >
                      🏠 Home
                    </button>
                    <button
                      type="button"
                      className="os1-pill-ink"
                      style={{ fontSize: 12, padding: "6px 12px" }}
                      onClick={() => void runMobileAction("android_key", { key: "back" }, dev.id)}
                    >
                      ◀ Back
                    </button>
                    <button
                      type="button"
                      className="os1-pill-ink"
                      style={{ fontSize: 12, padding: "6px 12px" }}
                      onClick={() => void runMobileAction("android_open", { app: "browser" }, dev.id)}
                    >
                      🌐 Web
                    </button>
                    <button
                      type="button"
                      className="os1-pill-ink"
                      style={{ fontSize: 12, padding: "6px 12px" }}
                      onClick={() => refreshMobileScreen(dev.id)}
                    >
                      📸 Capture Screen
                    </button>
                  </div>

                  {/* Input typing */}
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (mobileInputText.trim()) {
                        void runMobileAction("android_type", { text: mobileInputText }, dev.id);
                        setMobileInputText("");
                      }
                    }}
                    style={{ display: "flex", gap: 8, marginTop: 4 }}
                  >
                    <input
                      type="text"
                      className="os1-input-ink"
                      placeholder="Type text to mobile screen…"
                      value={mobileInputText}
                      onChange={(e) => setMobileInputText(e.target.value)}
                      style={{
                        flex: 1,
                        padding: "8px 12px",
                        borderRadius: 8,
                        border: "1px solid rgba(56,40,30,0.15)",
                        background: "rgba(255,255,255,0.7)",
                        color: "var(--ink)",
                        fontSize: 12,
                        outline: "none",
                      }}
                    />
                    <button
                      type="submit"
                      style={{
                        padding: "8px 14px",
                        borderRadius: 8,
                        border: "none",
                        background: "var(--coral-deep)",
                        color: "#fff",
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      Send
                    </button>
                  </form>
                </div>
              ))
            ) : (
              <div style={{ padding: "12px 14px", borderRadius: 10, background: "rgba(56,40,30,0.03)", color: "var(--ink-dim)", fontSize: 13 }}>
                No active Android phone or emulator running yet. Launch an emulator or connect a device above to begin streaming.
              </div>
            )}

            {/* iOS Devices Card */}
            {mobileData.ios_devices.length > 0 && (
              <div
                style={{
                  padding: "16px 18px",
                  borderRadius: 14,
                  background: "rgba(56, 40, 30, 0.04)",
                  border: "1px solid rgba(56, 40, 30, 0.1)",
                  display: "grid",
                  gap: 10,
                }}
              >
                <div style={{ fontSize: 11, color: "var(--teal)", fontWeight: 600 }}>● APPLE IOS AUTOMATION</div>
                {mobileData.ios_devices.map((iosDev) => (
                  <div key={iosDev.id} style={{ display: "grid", gap: 8 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                      <div>
                        <div style={{ font: "500 14px var(--font-sans)", color: "var(--ink)" }}>{iosDev.model}</div>
                        <div style={{ fontSize: 12, color: "var(--ink-dim)" }}>
                          {iosDev.shortcuts_count
                            ? `${iosDev.shortcuts_count} Shortcuts ready (${(iosDev.shortcuts || []).slice(0, 3).join(", ")})`
                            : iosDev.status}
                        </div>
                      </div>
                    </div>
                    {iosDev.shortcuts && iosDev.shortcuts.length > 0 && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                        {iosDev.shortcuts.slice(0, 4).map((sc: string) => (
                          <button
                            key={sc}
                            type="button"
                            className="os1-pill-ink"
                            style={{ fontSize: 11, padding: "4px 10px" }}
                            onClick={() => void runMobileAction("ios_shortcut", { shortcut: sc })}
                          >
                            ⚡ Run {sc}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Live Mobile Device Display Viewport */}
          <div
            className="os1-studio-card"
            style={{
              padding: 20,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "space-between",
              background: "#140804",
              borderRadius: 20,
              border: "1px solid rgba(255, 253, 249, 0.12)",
              minHeight: 480,
              overflow: "hidden",
            }}
          >
            <div style={{ width: "100%", display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ width: 8, height: 8, borderRadius: "50%", background: "#6ee7b7", display: "inline-block" }} />
                <span style={{ fontSize: 11, color: "#6ee7b7", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                  MOBILE SCREEN VIEWPORT
                </span>
              </div>
              <button
                type="button"
                onClick={() => refreshMobileScreen(mobileData.android_devices[0]?.id)}
                style={{
                  padding: "4px 10px",
                  borderRadius: 6,
                  border: "1px solid rgba(255,255,255,0.15)",
                  background: "rgba(255,255,255,0.06)",
                  color: "rgba(255,255,255,0.85)",
                  fontSize: 11,
                  cursor: "pointer",
                }}
              >
                📸 Capture Screen
              </button>
            </div>

            {mobileScreenUrl && !mobileScreenError ? (
              <div style={{ textAlign: "center", width: "100%", flex: 1, display: "flex", flexDirection: "column", justifyContent: "center", alignItems: "center" }}>
                <img
                  src={mobileScreenUrl}
                  alt="Mobile Live Frame"
                  onLoad={() => setMobileScreenError(null)}
                  onError={() => setMobileScreenError("No active Android screen available — connect a device or launch an emulator first.")}
                  style={{
                    maxHeight: 410,
                    maxWidth: "100%",
                    borderRadius: 12,
                    boxShadow: "0 14px 40px rgba(0,0,0,0.7)",
                    objectFit: "contain",
                    border: "1px solid rgba(255,255,255,0.1)",
                  }}
                />
              </div>
            ) : (
              <div style={{ textAlign: "center", color: "rgba(255,253,249,0.65)", fontFamily: "var(--font-mono)", fontSize: 13, margin: "auto", padding: "0 16px" }}>
                <div style={{ fontSize: 36, marginBottom: 12 }}>📱</div>
                <div>{mobileScreenError ? "Mobile Screen Standby" : "Live Mobile Mirror Standby"}</div>
                <div style={{ fontSize: 11, marginTop: 6, color: "rgba(255,253,249,0.45)", maxWidth: 340 }}>
                  {mobileScreenError || "Click \"Capture Screen\" to mirror active Android or iOS frame."}
                </div>
              </div>
            )}

            <div style={{ width: "100%", textAlign: "center", marginTop: 8, fontSize: 10, color: "rgba(255,253,249,0.3)", fontFamily: "var(--font-mono)" }}>
              Real ADB Framebuffer · Apple Continuity Video Stream
            </div>
          </div>
        </div>
      ) : (
        /* Kiri Containers View (Rust microVM Docker Replacement) */
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 380px), 1fr))", gap: 20, minHeight: 0 }}>
          {/* Left Column: Kiri Status, Quick Run, Launch Form, and Active Containers */}
          <div className="os1-paper-card os1-scroll" style={{ padding: 24, display: "grid", gap: 16, alignContent: "start", maxHeight: "calc(100vh - 220px)", overflowY: "auto" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                Kiri Container Runtime Engine
              </span>
              <span className="os1-mono" style={{ fontSize: 11, color: "var(--teal)" }}>
                ● Native Rust MicroVM · Zero Docker Bloat
              </span>
            </div>

            {/* Kiri Engine Status Card */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 14,
                background: "rgba(56, 40, 30, 0.04)",
                border: "1px solid rgba(56, 40, 30, 0.12)",
                display: "grid",
                gap: 8,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
                <div style={{ fontSize: 11, color: "var(--coral-deep)", fontWeight: 700, letterSpacing: "0.04em" }}>
                  📦 KIRI {kiriStatus?.version || "RUNTIME"} (RUST ENGINE)
                </div>
                <span
                  className="os1-mono"
                  style={{
                    fontSize: 10,
                    padding: "2px 8px",
                    borderRadius: 999,
                    background: kiriStatus?.running ? "rgba(42, 138, 126, 0.15)" : "rgba(56, 40, 30, 0.08)",
                    color: kiriStatus?.running ? "var(--teal)" : "var(--ink-dim)",
                  }}
                >
                  {kiriLoading && !kiriStatus
                    ? "Checking…"
                    : kiriStatus?.running
                      ? "Socket Active"
                      : kiriStatus?.installed
                        ? "Installed (Stopped)"
                        : kiriError
                          ? "Unavailable"
                          : "Not Installed"}
                </span>
              </div>
              {kiriError && (
                <div style={{ fontSize: 11, color: "var(--crimson)" }}>{kiriError}</div>
              )}
              <div style={{ font: "600 15px var(--font-sans)", color: "var(--ink)" }}>
                Lightweight Docker Alternative for macOS & Linux
              </div>
              <div style={{ fontSize: 12, color: "var(--ink-dim)", display: "flex", flexWrap: "wrap", gap: 8 }}>
                <span>⚡ ~15MB Idle RAM</span>
                <span>•</span>
                <span>⚡ &lt;10ms Cold Start</span>
                <span>•</span>
                <span>🔌 {kiriStatus?.socket || "~/.kiri/run/docker.sock"}</span>
              </div>
              <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-dim)" }}>
                Docker CLI context: <span style={{ color: "var(--coral-deep)", fontWeight: 600 }}>kiri</span> · Docker commands (`docker run`, `docker ps`) map directly to Kiri.
              </div>

              <div style={{ display: "flex", gap: 8, marginTop: 4, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="os1-pill-ink primary"
                  style={{ fontSize: 11, padding: "5px 12px" }}
                  onClick={() => void runKiriAction("open_gui")}
                >
                  🖥️ Open Kiri App
                </button>
                <button
                  type="button"
                  className="os1-pill-ink"
                  disabled={kiriLoading}
                  style={{ fontSize: 11, padding: "5px 12px" }}
                  onClick={() => void loadKiriStatus()}
                >
                  {kiriLoading ? "Refreshing…" : "🔄 Refresh Status"}
                </button>
              </div>
            </div>

            {/* Quick Presets Section */}
            <div style={{ display: "grid", gap: 8 }}>
              <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)", letterSpacing: "0.02em" }}>
                ⚡ Quick Launch Sandboxes (Pre-tested Images)
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 8 }}>
                <button
                  type="button"
                  onClick={() => void runKiriAction("run", { image: "alpine", command: "uname -a" })}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 10,
                    border: "1px solid rgba(56,40,30,0.12)",
                    background: "rgba(56,40,30,0.02)",
                    textAlign: "left",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 12, color: "var(--coral-deep)" }}>🏔️ Alpine Linux</div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)" }}>5MB base OS run test</div>
                </button>

                <button
                  type="button"
                  onClick={() => void runKiriAction("run", { image: "nginx:alpine", name: "kiri-nginx", ports: "8080:80" })}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 10,
                    border: "1px solid rgba(56,40,30,0.12)",
                    background: "rgba(56,40,30,0.02)",
                    textAlign: "left",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 12, color: "var(--coral-deep)" }}>🌐 Nginx Web</div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)" }}>Port 8080:80 web server</div>
                </button>

                <button
                  type="button"
                  onClick={() => void runKiriAction("run", { image: "redis:alpine", name: "kiri-redis", ports: "6379:6379" })}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 10,
                    border: "1px solid rgba(56,40,30,0.12)",
                    background: "rgba(56,40,30,0.02)",
                    textAlign: "left",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 12, color: "var(--coral-deep)" }}>⚡ Redis Cache</div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)" }}>Port 6379 key-value</div>
                </button>

                <button
                  type="button"
                  onClick={() => void runKiriAction("run", { image: "python:3.12-alpine", command: "python3 -c \"print('Hello from Kiri Python sandbox')\"" })}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 10,
                    border: "1px solid rgba(56,40,30,0.12)",
                    background: "rgba(56,40,30,0.02)",
                    textAlign: "left",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 12, color: "var(--coral-deep)" }}>🐍 Python 3.12</div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)" }}>Alpine Python runtime</div>
                </button>
              </div>
            </div>

            {/* Custom Run Form */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!kiriRunImage.trim()) return;
                void runKiriAction("run", {
                  image: kiriRunImage.trim(),
                  name: kiriRunName.trim() || undefined,
                  ports: kiriRunPort.trim() || undefined,
                  command: kiriRunCmd.trim() || undefined,
                });
              }}
              style={{
                padding: "14px 16px",
                borderRadius: 14,
                background: "rgba(56,40,30,0.03)",
                border: "1px solid rgba(56,40,30,0.1)",
                display: "grid",
                gap: 10,
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)" }}>
                🚀 Launch Custom Container
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)", marginBottom: 3 }}>IMAGE NAME</div>
                  <input
                    type="text"
                    className="os1-input-ink"
                    value={kiriRunImage}
                    onChange={(e) => setKiriRunImage(e.target.value)}
                    placeholder="e.g. alpine, ubuntu:latest"
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      borderRadius: 8,
                      border: "1px solid rgba(56,40,30,0.15)",
                      color: "var(--ink)",
                      fontSize: 12,
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                </div>
                <div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)", marginBottom: 3 }}>CONTAINER NAME (OPTIONAL)</div>
                  <input
                    type="text"
                    className="os1-input-ink"
                    value={kiriRunName}
                    onChange={(e) => setKiriRunName(e.target.value)}
                    placeholder="e.g. my-app"
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      borderRadius: 8,
                      border: "1px solid rgba(56,40,30,0.15)",
                      color: "var(--ink)",
                      fontSize: 12,
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                </div>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)", marginBottom: 3 }}>PORT (HOST:CONTAINER)</div>
                  <input
                    type="text"
                    className="os1-input-ink"
                    value={kiriRunPort}
                    onChange={(e) => setKiriRunPort(e.target.value)}
                    placeholder="e.g. 3000:3000"
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      borderRadius: 8,
                      border: "1px solid rgba(56,40,30,0.15)",
                      color: "var(--ink)",
                      fontSize: 12,
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                </div>
                <div>
                  <div style={{ fontSize: 10, color: "var(--ink-dim)", marginBottom: 3 }}>COMMAND / ARGS</div>
                  <input
                    type="text"
                    className="os1-input-ink"
                    value={kiriRunCmd}
                    onChange={(e) => setKiriRunCmd(e.target.value)}
                    placeholder="e.g. sleep 3600"
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      borderRadius: 8,
                      border: "1px solid rgba(56,40,30,0.15)",
                      color: "var(--ink)",
                      fontSize: 12,
                      fontFamily: "var(--font-mono)",
                    }}
                  />
                </div>
              </div>
              <button
                type="submit"
                className="os1-pill-ink primary"
                style={{
                  padding: "8px 16px",
                  fontSize: 12,
                  fontWeight: 600,
                  marginTop: 2,
                }}
              >
                Run Container with Kiri
              </button>
            </form>

            {/* Containers Table / List */}
            <div style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)" }}>
                  Containers ({kiriContainers.length})
                </span>
                <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-dim)" }}>
                  `docker ps -a` synced
                </span>
              </div>

              {kiriContainers.length === 0 ? (
                <div
                  style={{
                    padding: "16px",
                    borderRadius: 12,
                    background: "rgba(56,40,30,0.03)",
                    border: "1px dashed rgba(56,40,30,0.12)",
                    fontSize: 12,
                    color: "var(--ink-dim)",
                    textAlign: "center",
                  }}
                >
                  No containers running right now. Click any quick template above or run `docker run` in your terminal!
                </div>
              ) : (
                kiriContainers.map((c: any, idx: number) => (
                  <div
                    key={c.id || idx}
                    style={{
                      padding: "12px 14px",
                      borderRadius: 12,
                      background: "rgba(56,40,30,0.03)",
                      border: "1px solid rgba(56,40,30,0.08)",
                      display: "grid",
                      gap: 6,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ fontWeight: 600, fontSize: 13, color: "var(--ink)" }}>
                        {c.name || c.id?.slice(0, 12) || "Container"}
                      </span>
                      <span
                        className="os1-mono"
                        style={{
                          fontSize: 10,
                          padding: "2px 8px",
                          borderRadius: 999,
                          background: c.status?.toLowerCase().includes("up")
                            ? "rgba(42, 138, 126, 0.15)"
                            : "rgba(56, 40, 30, 0.08)",
                          color: c.status?.toLowerCase().includes("up") ? "var(--teal)" : "var(--ink-dim)",
                        }}
                      >
                        {c.status || "Ready"}
                      </span>
                    </div>

                    <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-dim)" }}>
                      Image: <span style={{ color: "var(--coral-deep)" }}>{c.image || "unknown"}</span> · ID: {c.id?.slice(0, 12)}
                    </div>

                    {c.ports && (
                      <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-dim)" }}>
                        Ports: {c.ports}
                      </div>
                    )}

                    <div style={{ display: "flex", gap: 6, marginTop: 4 }}>
                      <button
                        type="button"
                        onClick={() => void runKiriAction("logs", { container_id: c.id || c.name })}
                        style={{
                          padding: "4px 8px",
                          borderRadius: 6,
                          border: "1px solid rgba(56,40,30,0.15)",
                          background: "var(--paper)",
                          color: "var(--ink)",
                          fontSize: 10,
                          cursor: "pointer",
                        }}
                      >
                        📜 Logs
                      </button>
                      <button
                        type="button"
                        onClick={() => void runKiriAction("stop", { container_id: c.id || c.name })}
                        style={{
                          padding: "4px 8px",
                          borderRadius: 6,
                          border: "1px solid rgba(56,40,30,0.15)",
                          background: "var(--paper)",
                          color: "var(--crimson)",
                          fontSize: 10,
                          cursor: "pointer",
                        }}
                      >
                        🛑 Stop
                      </button>
                      <button
                        type="button"
                        onClick={() => void runKiriAction("remove", { container_id: c.id || c.name, force: true })}
                        style={{
                          padding: "4px 8px",
                          borderRadius: 6,
                          border: "1px solid rgba(56,40,30,0.15)",
                          background: "var(--paper)",
                          color: "var(--crimson)",
                          fontSize: 10,
                          cursor: "pointer",
                        }}
                      >
                        🗑️ Remove
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Right Column: Kiri Terminal Logs and Architecture Cheatsheet */}
          <div
            className="os1-studio-card"
            style={{
              padding: 20,
              display: "flex",
              flexDirection: "column",
              background: "#140804",
              borderRadius: 20,
              border: "1px solid rgba(255, 253, 249, 0.12)",
              minHeight: 480,
              overflow: "hidden",
            }}
          >
            <div style={{ width: "100%", display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ width: 8, height: 8, borderRadius: "50%", background: "#6ee7b7", display: "inline-block" }} />
                <span style={{ fontSize: 11, color: "#6ee7b7", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                  KIRI CONTAINER ENGINE TERMINAL & LOGS
                </span>
              </div>
              <button
                type="button"
                onClick={() => setKiriLogs("Logs cleared.")}
                style={{
                  padding: "4px 10px",
                  borderRadius: 6,
                  border: "1px solid rgba(255,255,255,0.15)",
                  background: "rgba(255,255,255,0.06)",
                  color: "rgba(255,255,255,0.85)",
                  fontSize: 11,
                  cursor: "pointer",
                }}
              >
                Clear
              </button>
            </div>

            {/* Terminal Viewport */}
            <div
              style={{
                flex: 1,
                background: "#0d0502",
                borderRadius: 12,
                padding: 14,
                fontFamily: "var(--font-mono)",
                fontSize: 11,
                lineHeight: 1.6,
                color: "#6ee7b7",
                overflowY: "auto",
                maxHeight: 280,
                border: "1px solid rgba(255,253,249,0.08)",
                whiteSpace: "pre-wrap",
                wordBreak: "break-all",
              }}
            >
              {kiriLogs}
            </div>

            {/* Architecture & Command Reference */}
            <div
              style={{
                marginTop: 16,
                display: "grid",
                gap: 8,
                padding: 12,
                borderRadius: 12,
                background: "rgba(255,253,249,0.03)",
                border: "1px solid rgba(255,253,249,0.06)",
              }}
            >
              <div style={{ fontSize: 11, color: "#fcd34d", fontWeight: 600, letterSpacing: "0.04em" }}>
                💡 KIRI CLI & DOCKER COMPATIBILITY
              </div>
              <div style={{ fontSize: 11, color: "rgba(255,253,249,0.7)", lineHeight: 1.5 }}>
                Kiri replaces Docker Desktop entirely with a hyper-lean Rust microVM:
              </div>
              <div style={{ display: "grid", gap: 4, fontFamily: "var(--font-mono)", fontSize: 10, color: "rgba(255,253,249,0.85)" }}>
                <div><span style={{ color: "#6ee7b7" }}>$ kiri run -d -p 8080:80 nginx:alpine</span> # Run web server</div>
                <div><span style={{ color: "#6ee7b7" }}>$ docker ps</span> # Standard Docker CLI routes to Kiri socket</div>
                <div><span style={{ color: "#6ee7b7" }}>$ kiri share 8080</span> # Expose port with instant secure public URL</div>
                <div><span style={{ color: "#6ee7b7" }}>$ kiri k8s</span> # Zero-config lightweight Kubernetes cluster</div>
              </div>
            </div>

            <div style={{ width: "100%", textAlign: "center", marginTop: 12, fontSize: 10, color: "rgba(255,253,249,0.3)", fontFamily: "var(--font-mono)" }}>
              Kiri 0.2.2 Engine · unix://~/.kiri/run/docker.sock · 100% Docker CLI Parity
            </div>
          </div>
        </div>
      )}

      <div style={{ textAlign: "center" }} className="os1-mono">
        Native macOS CoreGraphics · Real Android ADB · Apple Shortcuts Pipeline · Kiri Rust Containers (Docker Replacement)
      </div>
    </div>
  );
}

/**
 * Paper 10 — Her own computer (Orgo cloud VM): embedded noVNC viewer over orchestrator WSS proxy
 * (read-only by default, toggleable control) + live Autonomous Workstation console + "While you were away" log.
 */
interface TerminalLogEntry {
  time: string;
  text: string;
}

function nowTimeStr(): string {
  return new Date().toISOString().slice(11, 19);
}

export function HerComputerSurface({
  herComputer,
  config,
  personaGender = "female",
  fetchVncSession,
  onBack,
  onAction,
}: {
  herComputer: HerComputerState;
  config: MaveConfig;
  personaGender?: "male" | "female";
  fetchVncSession: () => Promise<{ wsPath: string; password: string; readOnlyDefault: boolean; resolution: string }>;
  onBack: () => void;
  onAction?: (opts: { phrase?: string; target?: string; action?: string; payload?: Record<string, unknown> }) => void;
  onSay?: (phrase: string) => void;
}) {
  const isPreview = typeof window !== "undefined" && window.location.hash.includes("preview=");
  const screenRef = useRef<HTMLDivElement>(null);
  const rfbRef = useRef<{ viewOnly: boolean; disconnect: () => void } | null>(null);
  const [status, setStatus] = useState<"connecting" | "connected" | "error" | "preview">(isPreview ? "preview" : "connecting");
  const [error, setError] = useState("");
  const [vncRetryTick, setVncRetryTick] = useState(0);
  const [viewOnly, setViewOnly] = useState(true);
  const [inputCmd, setInputCmd] = useState("");
  const [isProcessing, setIsProcessing] = useState(false);
  const [activeBrainLabel, setActiveBrainLabel] = useState<string>(isPreview ? "Local Primary Brain" : "Checking…");
  const [kiriSummary, setKiriSummary] = useState<string>(isPreview ? "Kiri Standby" : "Checking…");
  const [terminalLogs, setTerminalLogs] = useState<TerminalLogEntry[]>(() => {
    const base: TerminalLogEntry[] = [
      { time: nowTimeStr(), text: "sys.mount: Connected to MAVE autonomous workstation." },
    ];
    for (const item of herComputer.recentActivity.slice(0, 4)) {
      const t = item.created_at ? new Date(item.created_at * 1000).toISOString().slice(11, 19) : nowTimeStr();
      base.push({ time: t, text: `activity: ${item.title}${item.detail ? ` — ${item.detail}` : ""}` });
    }
    return base;
  });

  const appendLog = useCallback((text: string) => {
    setTerminalLogs((prev) => [...prev, { time: nowTimeStr(), text }]);
  }, []);

  useEffect(() => {
    if (isPreview) return;
    let alive = true;
    const base = apiBase(config);
    const headers = authHeaders(config);

    void fetch(`${base}/mave/cluster/status`, { headers })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!alive || !data) return;
        if (data.active_model) {
          setActiveBrainLabel(data.active_model);
          appendLog(`llm.engine: ${data.active_model} ready.`);
        }
      })
      .catch(() => {
        if (alive) setActiveBrainLabel("Standby");
      });

    void fetch(`${base}/mave/kiri/status`, { headers })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!alive || !data) return;
        const summary = data.running ? "Kiri Socket Active" : data.installed ? "Kiri Installed (Standby)" : "Local Sandbox";
        setKiriSummary(summary);
        appendLog(`kiri.runtime: ${summary} (${data.socket || "~/.kiri/run/docker.sock"})`);
      })
      .catch(() => {
        if (alive) setKiriSummary("Local Sandbox");
      });

    return () => {
      alive = false;
    };
  }, [config?.orchestratorUrl, config?.clientToken, isPreview, appendLog]);

  useEffect(() => {
    if (isPreview) {
      setStatus("preview");
      return;
    }
    let alive = true;
    void (async () => {
      try {
        setStatus("connecting");
        setError("");
        const sess = await fetchVncSession();
        if (!alive || !screenRef.current) return;
        const { default: RFB } = await import("@novnc/novnc");
        if (!alive || !screenRef.current) return;

        const baseWs = config.orchestratorUrl.replace(/\/$/, "").replace(/^http/, "ws");
        const wsUrl = withAuthQuery(`${baseWs}${sess.wsPath}`, config);

        screenRef.current.innerHTML = "";
        const rfb = new RFB(screenRef.current, wsUrl, {
          credentials: { password: sess.password || "" },
        });
        rfb.viewOnly = sess.readOnlyDefault;
        setViewOnly(sess.readOnlyDefault);
        rfb.scaleViewport = true;
        rfb.resizeSession = false;
        rfb.clipViewport = false;
        rfb.qualityLevel = 6;
        rfb.compressionLevel = 2;
        rfb.showDotCursor = true;
        rfb.addEventListener("connect", () => alive && setStatus("connected"));
        rfb.addEventListener("disconnect", () => {
          if (!alive) return;
          setStatus("error");
          setError("VNC desktop stream disconnected.");
        });
        rfb.addEventListener("securityfailure", () => {
          if (!alive) return;
          setError("VNC authentication failed");
          setStatus("error");
        });
        rfbRef.current = rfb;
      } catch (err) {
        if (!alive) return;
        setError(err instanceof Error ? err.message : String(err));
        setStatus("error");
      }
    })();

    return () => {
      alive = false;
      try {
        rfbRef.current?.disconnect();
      } catch {
        /* ignore */
      }
      rfbRef.current = null;
    };
  }, [config.clientToken, config.orchestratorUrl, fetchVncSession, isPreview, vncRetryTick]);

  const toggleControl = () => {
    const next = !viewOnly;
    setViewOnly(next);
    if (rfbRef.current) rfbRef.current.viewOnly = next;
  };

  const handleRunCommand = async (cmdText?: string) => {
    const text = (cmdText || inputCmd).trim();
    if (!text || isProcessing) return;
    setInputCmd("");
    setIsProcessing(true);
    appendLog(`user@workstation:~$ ${text}`);

    try {
      const res = await fetch(`${apiBase(config)}/mave/chat`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({
          phrase: text,
          history: [],
          model: "mave-smart",
        }),
      });

      if (res.ok) {
        const data = await res.json();
        const reply = data.reply || "Completed.";
        appendLog(`[mave] ${reply}`);
        speakTextWithMave(reply);
      } else {
        appendLog(`[error] Workstation request failed (${res.status}).`);
      }
    } catch (err) {
      appendLog(`[error] Could not reach workstation: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setIsProcessing(false);
    }
  };

  return (
    <div className="os1-surface-container" style={{ gridTemplateRows: "auto 1fr" }}>
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            10 · {personaGender === "male" ? "His" : "Her"} own computer · Autonomous Workstation
          </div>
          <h2 className="os1-surface-title">MAVE's desktop</h2>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          {status === "connected" ? (
            <button type="button" className="os1-pill" onClick={toggleControl}>
              {viewOnly ? "“Take control” (watching)" : "“Watch only” (interactive)"}
            </button>
          ) : status === "error" ? (
            <button type="button" className="os1-pill" onClick={() => setVncRetryTick((n) => n + 1)}>
              Retry VNC stream
            </button>
          ) : null}
          <button type="button" className="os1-pill" onClick={onBack}>
            Back to talking
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 360px), 1fr))", gap: 20, minHeight: 0 }}>
        {/* Live noVNC viewport or Autonomous Workstation */}
        <div
          style={{
            position: "relative",
            borderRadius: 22,
            overflow: "hidden",
            background: "#1c0e09",
            boxShadow: "0 24px 64px rgba(56, 20, 10, 0.34)",
            border: "1px solid rgba(255,253,249,0.18)",
            display: "flex",
            flexDirection: "column",
            minHeight: 420,
          }}
        >
          {/* Always mount screenRef container so RFB can attach and trigger "connect" */}
          <div
            ref={screenRef}
            style={{
              position: "absolute",
              inset: 0,
              display: status === "connected" ? "block" : "none",
            }}
          />

          {status !== "connected" && (
            <div
              style={{
                flex: 1,
                display: "flex",
                flexDirection: "column",
                background: "linear-gradient(180deg, #180c07 0%, #100603 100%)",
                padding: "46px 24px 20px",
                color: "#f5e6d3",
                fontFamily: "var(--font-mono, monospace)",
                overflow: "hidden",
              }}
            >
              {/* Terminal Title Bar */}
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                  borderBottom: "1px solid rgba(255, 253, 249, 0.12)",
                  paddingBottom: 12,
                  marginBottom: 16,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span
                    style={{
                      width: 9,
                      height: 9,
                      borderRadius: "50%",
                      background: status === "error" ? "#fbbf24" : "#34d399",
                      boxShadow: status === "error" ? "0 0 10px #fbbf24" : "0 0 10px #34d399",
                      display: "inline-block",
                    }}
                  />
                  <span style={{ fontSize: 13, fontWeight: 500, letterSpacing: "0.05em", color: "#6ee7b7" }}>
                    ● AUTONOMOUS WORKSTATION CONSOLE
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "rgba(255, 253, 249, 0.6)" }}>
                  {error ? `VNC standby (${error})` : herComputer.resolution || "Workstation"}
                </div>
              </div>

              {/* System Diagnostics Strip */}
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 140px), 1fr))",
                  gap: 10,
                  marginBottom: 16,
                }}
              >
                <div
                  style={{
                    background: "rgba(255, 253, 249, 0.05)",
                    border: "1px solid rgba(255, 253, 249, 0.08)",
                    borderRadius: 10,
                    padding: "8px 12px",
                    fontSize: 11,
                  }}
                >
                  <div style={{ color: "rgba(255, 253, 249, 0.45)", marginBottom: 2 }}>MODEL ENGINE</div>
                  <div style={{ color: "#fef3c7", fontWeight: 600 }}>{activeBrainLabel}</div>
                </div>
                <div
                  style={{
                    background: "rgba(255, 253, 249, 0.05)",
                    border: "1px solid rgba(255, 253, 249, 0.08)",
                    borderRadius: 10,
                    padding: "8px 12px",
                    fontSize: 11,
                  }}
                >
                  <div style={{ color: "rgba(255, 253, 249, 0.45)", marginBottom: 2 }}>STATE LEDGER</div>
                  <div style={{ color: "#6ee7b7", fontWeight: 600 }}>SQLite Store (Synced)</div>
                </div>
                <div
                  style={{
                    background: "rgba(255, 253, 249, 0.05)",
                    border: "1px solid rgba(255, 253, 249, 0.08)",
                    borderRadius: 10,
                    padding: "8px 12px",
                    fontSize: 11,
                  }}
                >
                  <div style={{ color: "rgba(255, 253, 249, 0.45)", marginBottom: 2 }}>WORKSTATION</div>
                  <div style={{ color: "#93c5fd", fontWeight: 600 }}>{herComputer.online ? "Online" : "Standby"}</div>
                </div>
                <div
                  style={{
                    background: "rgba(255, 253, 249, 0.05)",
                    border: "1px solid rgba(255, 253, 249, 0.08)",
                    borderRadius: 10,
                    padding: "8px 12px",
                    fontSize: 11,
                  }}
                >
                  <div style={{ color: "rgba(255, 253, 249, 0.45)", marginBottom: 2 }}>CONTAINER RUNTIME</div>
                  <div style={{ color: "#fcd34d", fontWeight: 600 }}>{kiriSummary}</div>
                </div>
              </div>

              {/* Terminal Logs Viewport */}
              <div
                className="os1-scroll"
                style={{
                  flex: 1,
                  background: "rgba(0, 0, 0, 0.35)",
                  border: "1px solid rgba(255, 253, 249, 0.06)",
                  borderRadius: 12,
                  padding: "14px 16px",
                  fontSize: 12,
                  lineHeight: "1.65",
                  overflowY: "auto",
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                }}
              >
                {terminalLogs.map((log, i) => (
                  <div
                    key={i}
                    style={{
                      color: log.text.startsWith("user@")
                        ? "#93c5fd"
                        : log.text.startsWith("[error]")
                          ? "#fca5a5"
                          : log.text.startsWith("[mave]")
                            ? "#fcd34d"
                            : "rgba(255, 253, 249, 0.78)",
                    }}
                  >
                    <span style={{ color: "rgba(255, 253, 249, 0.35)", marginRight: 8 }}>
                      {log.time}
                    </span>
                    {log.text}
                  </div>
                ))}
              </div>

              {/* Quick Action Suggestions */}
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 8,
                  marginTop: 12,
                  marginBottom: 10,
                }}
              >
                <button
                  type="button"
                  onClick={() => {
                    onAction?.({ target: "inbox", action: "trash_newsletters" });
                    appendLog("mail.triage: Dispatched newsletter cleanup request");
                  }}
                  style={{
                    background: "rgba(255, 253, 249, 0.08)",
                    border: "1px solid rgba(255, 253, 249, 0.15)",
                    borderRadius: 999,
                    padding: "4px 12px",
                    color: "#f5e6d3",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  ⚡ Trash newsletters
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onAction?.({ target: "surface", action: "made_just_now" });
                    appendLog("canvas: Opened Made just now cards");
                  }}
                  style={{
                    background: "rgba(255, 253, 249, 0.08)",
                    border: "1px solid rgba(255, 253, 249, 0.15)",
                    borderRadius: 999,
                    padding: "4px 12px",
                    color: "#f5e6d3",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  ⚡ Open Canvas
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onAction?.({ target: "surface", action: "swarm" });
                    appendLog("swarm: Opened parallel agent runs view");
                  }}
                  style={{
                    background: "rgba(255, 253, 249, 0.08)",
                    border: "1px solid rgba(255, 253, 249, 0.15)",
                    borderRadius: 999,
                    padding: "4px 12px",
                    color: "#f5e6d3",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  ⚡ Swarm runs
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onAction?.({ target: "surface", action: "memory" });
                    appendLog("memory: Opened emotional memory ledger");
                  }}
                  style={{
                    background: "rgba(255, 253, 249, 0.08)",
                    border: "1px solid rgba(255, 253, 249, 0.15)",
                    borderRadius: 999,
                    padding: "4px 12px",
                    color: "#f5e6d3",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  ⚡ Memory ledger
                </button>
              </div>

              {/* Command Prompt Input */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleRunCommand();
                }}
                style={{
                  display: "flex",
                  gap: 10,
                  alignItems: "center",
                  background: "rgba(0, 0, 0, 0.4)",
                  border: "1px solid rgba(255, 253, 249, 0.18)",
                  borderRadius: 10,
                  padding: "4px 10px",
                }}
              >
                <span style={{ color: "#34d399", fontWeight: 600, fontSize: 13 }}>$</span>
                <input
                  type="text"
                  value={inputCmd}
                  onChange={(e) => setInputCmd(e.target.value)}
                  placeholder="Ask MAVE's workstation anything or run a command..."
                  disabled={isProcessing}
                  style={{
                    flex: 1,
                    background: "transparent",
                    border: "none",
                    outline: "none",
                    color: "#fff",
                    fontSize: 12,
                    fontFamily: "inherit",
                  }}
                />
                <button
                  type="submit"
                  disabled={isProcessing || !inputCmd.trim()}
                  style={{
                    background: "rgba(255, 253, 249, 0.15)",
                    border: "none",
                    borderRadius: 6,
                    padding: "4px 10px",
                    color: "#fff",
                    fontSize: 11,
                    cursor: isProcessing ? "not-allowed" : "pointer",
                  }}
                >
                  {isProcessing ? "Running..." : "Enter"}
                </button>
              </form>
            </div>
          )}

          <div
            className="os1-mono"
            style={{
              position: "absolute",
              top: 14,
              left: 16,
              padding: "4px 10px",
              borderRadius: 999,
              background: "rgba(28,14,9,0.72)",
              fontSize: 10,
              color: "#8fa88f",
              zIndex: 10,
            }}
          >
            ● {status === "connected" ? (viewOnly ? "LIVE · WATCHING" : "LIVE · INTERACTIVE") : "WORKSTATION · CONSOLE"}
          </div>
        </div>

        {/* "While you were away" log */}
        <div className="os1-studio-card os1-scroll" style={{ padding: 22, display: "grid", gap: 14, alignContent: "start" }}>
          <div className="os1-label" style={{ color: "var(--ink-dim)" }}>
            While you were away
          </div>
          {herComputer.recentActivity.length === 0 ? (
            <p style={{ margin: 0, font: "300 15px/1.5 var(--font-sans)", color: "var(--ink-dim)" }}>
              {personaGender === "male" ? "His" : "Her"} overnight research, scheduled jobs, and completed tasks appear here automatically.
            </p>
          ) : (
            herComputer.recentActivity.map((item) => (
              <div
                key={item.id}
                style={{
                  padding: "12px 14px",
                  borderRadius: 14,
                  background: "rgba(255, 253, 249, 0.72)",
                  boxShadow: "0 2px 8px rgba(56, 20, 10, 0.05)",
                }}
              >
                <div style={{ font: "500 14px/1.3 var(--font-sans)", color: "var(--ink)" }}>{item.title}</div>
                {item.detail && (
                  <div style={{ font: "300 13px/1.4 var(--font-sans)", color: "var(--ink-dim)", marginTop: 4 }}>
                    {item.detail}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
