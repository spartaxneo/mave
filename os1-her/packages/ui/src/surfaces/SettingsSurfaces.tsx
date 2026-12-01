import { type FormEvent, useEffect, useRef, useState } from "react";
import { SayChips } from "../components/SayChips";
import type { ConnectorItem, ConnectorPolicy, MaveConfig, MemoryCategory, MemoryItem, VoiceSettings } from "../types";
import { getActiveOrchestratorUrl, playNeuralSpeech, resolveMaveVoice, unlockAudioEngineSync } from "../useMave";

const POLICY_CYCLE: ConnectorPolicy[] = ["full_access", "ask_before_write", "read_only", "ask_every_time"];

function apiBase(config?: MaveConfig): string {
  return (config?.orchestratorUrl || getActiveOrchestratorUrl()).replace(/\/$/, "");
}

function authHeaders(config?: MaveConfig, withJson = false): Record<string, string> {
  return {
    ...(withJson ? { "Content-Type": "application/json" } : {}),
    ...(config?.clientToken ? { Authorization: `Bearer ${config.clientToken}` } : {}),
  };
}

/**
 * Paper 13 — Connectors: spoken status ("Mail · asks before sending") instead of toggle clutter,
 * plus live policy changes and Composio Connect Link flow.
 */
export function ConnectorsSurface({
  connectors,
  personaGender = "female",
  onUpdate,
  onConnect,
  onBack,
}: {
  connectors: ConnectorItem[];
  personaGender?: "male" | "female";
  onUpdate: (slug: string, patch: { policy?: ConnectorPolicy; connected?: boolean }) => void;
  onConnect: (slug: string) => Promise<{ ok: boolean; redirect_url?: string; message?: string }>;
  onBack: () => void;
}) {
  const [notice, setNotice] = useState<string | null>(null);
  const [connectingSlug, setConnectingSlug] = useState<string | null>(null);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  const showNotice = (msg: string) => {
    setNotice(msg);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      setNotice(null);
      timerRef.current = null;
    }, 4000);
  };

  const cyclePolicy = (c: ConnectorItem) => {
    const next = POLICY_CYCLE[(POLICY_CYCLE.indexOf(c.policy) + 1) % POLICY_CYCLE.length];
    onUpdate(c.slug, { policy: next });
  };

  const handleConnect = async (slug: string) => {
    if (connectingSlug) return;
    setConnectingSlug(slug);
    try {
      const res = await onConnect(slug);
      if (res.ok && res.redirect_url) {
        window.open(res.redirect_url, "_blank", "noopener");
        showNotice(`Opened Connect Link for ${slug}.`);
      } else {
        showNotice(res.message || `Composio not yet linked for ${slug}.`);
      }
    } catch {
      showNotice(`Could not start connection flow for ${slug}.`);
    } finally {
      setConnectingSlug(null);
    }
  };

  return (
    <div className="os1-surface-container">
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            13 · Connectors · Composio
          </div>
          <h2 className="os1-surface-title">What {personaGender === "male" ? "he" : "she"} can reach</h2>
        </div>
        <button type="button" className="os1-pill" onClick={onBack}>
          Back to talking
        </button>
      </div>

      <div className="os1-paper-card os1-scroll" style={{ padding: "12px 26px", display: "grid", alignContent: "start" }}>
        {connectors.length === 0 ? (
          <div style={{ padding: "28px 8px", textAlign: "center", color: "var(--ink-dim)" }}>
            <div style={{ font: "400 17px var(--font-sans)", color: "var(--ink)" }}>No connectors available yet.</div>
            <div style={{ font: "300 14px var(--font-sans)", marginTop: 6 }}>
              Connected apps and permission policies appear here once the orchestrator syncs.
            </div>
          </div>
        ) : (
          connectors.map((c, idx) => (
            <div
              key={c.slug}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 16,
                flexWrap: "wrap",
                padding: "18px 0",
                borderBottom: idx < connectors.length - 1 ? "1px solid var(--ink-faint)" : "none",
              }}
            >
              <div>
                <div style={{ font: "400 20px/1.2 var(--font-sans)", color: "var(--ink)" }}>{c.spoken_status}</div>
                <div className="os1-mono" style={{ fontSize: 11, color: "var(--ink-dim)", marginTop: 4 }}>
                  {c.slug} {c.account_label ? `· ${c.account_label}` : ""}
                </div>
              </div>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                <button type="button" className="os1-pill-ink" onClick={() => cyclePolicy(c)}>
                  Change rule
                </button>
                {!c.connected ? (
                  <button
                    type="button"
                    disabled={connectingSlug === c.slug}
                    className="os1-pill-ink primary"
                    onClick={() => void handleConnect(c.slug)}
                  >
                    {connectingSlug === c.slug ? "Opening…" : "Connect"}
                  </button>
                ) : (
                  <button type="button" className="os1-pill-ink" onClick={() => onUpdate(c.slug, { connected: false })}>
                    Disconnect
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      <div style={{ textAlign: "center", color: "var(--on-coral-dim)", fontSize: 14 }}>
        {notice ?? "Policy changes apply immediately at runtime. Composio Firewall is enabled."}
      </div>
    </div>
  );
}

/**
 * Paper 14 — Voice: CosyVoice 2 local presets (Warm / Bright / Grounded) + spoken warmth & pace tweaks.
 */
export function VoiceSurface({
  voice,
  personaGender = "female",
  onUpdate,
  onSay,
  onBack,
}: {
  voice: VoiceSettings;
  personaGender?: "male" | "female";
  onUpdate: (patch: Partial<VoiceSettings>) => void;
  onSay: (phrase: string) => void;
  onBack: () => void;
}) {
  const presets = [
    { key: "voice_1_warm", name: "Voice I", gender: "female" as const, desc: "Warm · unhurried · female persona", speed: 0.96, temperature: 0.72 },
    { key: "voice_2_bright", name: "Voice II", gender: "female" as const, desc: "Bright · lively · female persona", speed: 1.05, temperature: 0.65 },
    { key: "voice_male", name: "Voice III", gender: "male" as const, desc: "Grounded · calm · male persona", speed: 0.97, temperature: 0.68 },
  ];

  const [speedDraft, setSpeedDraft] = useState(voice.speed);
  const [tempDraft, setTempDraft] = useState(voice.temperature);
  const updateTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setSpeedDraft(voice.speed);
  }, [voice.speed]);

  useEffect(() => {
    setTempDraft(voice.temperature);
  }, [voice.temperature]);

  useEffect(() => {
    return () => {
      if (updateTimerRef.current !== null) window.clearTimeout(updateTimerRef.current);
    };
  }, []);

  const scheduleUpdate = (patch: Partial<VoiceSettings>) => {
    if (updateTimerRef.current !== null) window.clearTimeout(updateTimerRef.current);
    updateTimerRef.current = window.setTimeout(() => {
      updateTimerRef.current = null;
      onUpdate(patch);
    }, 180);
  };

  const activeGender = voice.personaGender ?? personaGender;

  const playVoiceSample = (voiceKey: string, gender: "male" | "female", speed: number, label: string) => {
    unlockAudioEngineSync();
    const sample = `This is ${label}. I'm right here with you.`;
    void playNeuralSpeech(sample, gender, undefined, undefined, undefined, {
      voiceKey,
      speed,
    }).then((ok) => {
      if (ok || typeof window === "undefined" || !("speechSynthesis" in window)) return;
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(sample);
      const matched = resolveMaveVoice(gender);
      if (matched) utt.voice = matched;
      utt.rate = Math.max(0.75, Math.min(1.3, speed));
      utt.pitch = gender === "male" ? 0.96 : 1;
      window.speechSynthesis.speak(utt);
    });
  };

  const handleSelectPreset = (p: (typeof presets)[0]) => {
    if (updateTimerRef.current !== null) {
      window.clearTimeout(updateTimerRef.current);
      updateTimerRef.current = null;
    }
    setSpeedDraft(p.speed);
    setTempDraft(p.temperature);
    onUpdate({
      voiceKey: p.key,
      voiceGender: p.gender,
      personaGender: p.gender,
      speed: p.speed,
      temperature: p.temperature,
    });
    playVoiceSample(p.key, p.gender, p.speed, p.name);
  };

  const activePreset = presets.find((p) => p.key === voice.voiceKey) ?? presets[0];

  return (
    <div className="os1-surface-container">
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            14 · Voice · {activeGender === "male" ? "Male companion (he/him)" : "Female companion (she/her)"}
          </div>
          <h2 className="os1-surface-title">How {activeGender === "male" ? "he" : "she"} sounds</h2>
        </div>
        <button type="button" className="os1-pill" onClick={onBack}>
          Back to talking
        </button>
      </div>

      <div className="os1-scroll" style={{ display: "grid", gap: 20, alignContent: "start" }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 200px), 1fr))", gap: 14 }}>
          {presets.map((p) => {
            const active = voice.voiceKey === p.key;
            return (
              <button
                key={p.key}
                type="button"
                onClick={() => handleSelectPreset(p)}
                className={active ? "os1-paper-card" : "os1-glass"}
                style={{
                  padding: 24,
                  textAlign: "left",
                  cursor: "pointer",
                  display: "grid",
                  gap: 8,
                  border: active ? "2px solid var(--paper)" : undefined,
                }}
              >
                <div className="os1-mono" style={{ fontSize: 11, color: active ? "var(--coral)" : "var(--on-coral-dim)" }}>
                  {active ? "● ACTIVE" : "PRESET"}
                </div>
                <div style={{ font: "300 28px var(--font-sans)" }}>{p.name}</div>
                <div style={{ font: "300 14px var(--font-sans)", opacity: 0.78 }}>{p.desc}</div>
              </button>
            );
          })}
        </div>

        <div className="os1-paper-card" style={{ padding: 26, display: "grid", gap: 20 }}>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 240px), 1fr))", gap: 24 }}>
            <label style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                  Pace
                </span>
                <span className="os1-mono">{speedDraft.toFixed(2)}×</span>
              </div>
              <input
                type="range"
                min={0.82}
                max={1.18}
                step={0.02}
                value={speedDraft}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  setSpeedDraft(val);
                  scheduleUpdate({ speed: val });
                }}
                style={{ accentColor: "var(--coral)" }}
              />
            </label>
            <label style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <span className="os1-label" style={{ color: "var(--ink-dim)" }}>
                  Warmth / expressiveness
                </span>
                <span className="os1-mono">{Math.round(tempDraft * 100)}%</span>
              </div>
              <input
                type="range"
                min={0.45}
                max={0.95}
                step={0.02}
                value={tempDraft}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  setTempDraft(val);
                  scheduleUpdate({ temperature: val });
                }}
                style={{ accentColor: "var(--coral)" }}
              />
            </label>
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button
              type="button"
              className="os1-pill-ink"
              onClick={() => playVoiceSample(voice.voiceKey || activePreset.key, activeGender, speedDraft, activePreset.name)}
            >
              Preview current voice
            </button>
          </div>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "center" }}>
        <SayChips chips={["A little warmer", "Slow down", "A little faster", "Back to talking"]} onSay={onSay} />
      </div>
    </div>
  );
}

const MEMORY_META: { key: MemoryCategory; label: string; color: string }[] = [
  { key: "people", label: "People", color: "var(--coral)" },
  { key: "places", label: "Places", color: "var(--teal)" },
  { key: "things_you_love", label: "Things you love", color: "var(--mustard)" },
  { key: "things_that_hurt", label: "Things that hurt", color: "var(--plum)" },
  { key: "promises", label: "Promises", color: "var(--cobalt)" },
  { key: "inside_jokes", label: "Inside jokes", color: "var(--coral)" },
  { key: "shared_moments", label: "Shared moments", color: "var(--teal)" },
];

/**
 * Paper 15 — Memory Ledger: categories with real hard-delete ("Yes, forget it" cascade).
 */
export function MemorySurface({
  memories,
  personaGender = "female",
  onAdd,
  onForget,
  onBack,
}: {
  memories: MemoryItem[];
  personaGender?: "male" | "female";
  onAdd: (category: MemoryCategory, summary: string) => void;
  onForget: (memoryId: string) => void;
  onBack: () => void;
}) {
  const [cat, setCat] = useState<MemoryCategory | "all">("all");
  const [draft, setDraft] = useState("");
  const [draftCat, setDraftCat] = useState<MemoryCategory>("things_you_love");

  const filtered = cat === "all" ? memories : memories.filter((m) => m.category === cat);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!draft.trim()) return;
    onAdd(draftCat, draft.trim());
    setDraft("");
  };

  return (
    <div className="os1-surface-container" style={{ gridTemplateRows: "auto auto 1fr auto", gap: 16 }}>
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            15 · Memory · Really gone when forgotten
          </div>
          <h2 className="os1-surface-title">What {personaGender === "male" ? "he" : "she"} remembers</h2>
        </div>
        <button type="button" className="os1-pill" onClick={onBack}>
          Back to talking
        </button>
      </div>

      {/* Category filter pills */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button
          type="button"
          className="os1-pill"
          style={{ background: cat === "all" ? "var(--paper)" : undefined, color: cat === "all" ? "var(--coral-deep)" : undefined }}
          onClick={() => setCat("all")}
        >
          All ({memories.length})
        </button>
        {MEMORY_META.map((m) => (
          <button
            key={m.key}
            type="button"
            className="os1-pill"
            style={{ background: cat === m.key ? "var(--paper)" : undefined, color: cat === m.key ? "var(--coral-deep)" : undefined }}
            onClick={() => setCat(m.key)}
          >
            {m.label}
          </button>
        ))}
      </div>

      {/* Ledger list */}
      <div
        className="os1-scroll"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(clamp(260px, 100%, 340px), 1fr))",
          gap: 14,
          alignContent: "start",
        }}
      >
        {filtered.length === 0 ? (
          <div className="os1-glass" style={{ gridColumn: "1 / -1", padding: 32, textAlign: "center" }}>
            <p className="os1-lead" style={{ margin: 0 }}>
              Nothing saved here yet.
            </p>
            <p style={{ margin: "6px 0 0", color: "var(--on-coral-dim)" }}>
              Moments worth keeping appear here automatically as you talk — or add one below.
            </p>
          </div>
        ) : (
          filtered.map((mem) => {
            const meta = MEMORY_META.find((m) => m.key === mem.category) ?? MEMORY_META[2];
            const dateStr =
              Number.isFinite(mem.created_at) && mem.created_at > 0
                ? new Date(mem.created_at * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" })
                : "Recent";
            return (
              <div key={mem.id} className="os1-paper-card" style={{ padding: "18px 20px", display: "grid", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="os1-mono" style={{ fontSize: 10, color: meta.color }}>
                    ● {meta.label}
                  </span>
                  <span className="os1-mono" style={{ fontSize: 10, color: "var(--ink-dim)" }}>
                    {dateStr}
                  </span>
                </div>
                <div style={{ font: "400 16px/1.4 var(--font-sans)", color: "var(--ink)" }}>{mem.summary}</div>
                {mem.detail && <div style={{ font: "300 13px/1.45 var(--font-sans)", color: "var(--ink-dim)" }}>{mem.detail}</div>}
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button
                    type="button"
                    className="os1-pill-ink"
                    style={{ fontSize: 12, padding: "5px 12px" }}
                    onClick={() => onForget(mem.id)}
                  >
                    Forget…
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Add a moment directly */}
      <form onSubmit={submit} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <select
          value={draftCat}
          onChange={(e) => setDraftCat(e.target.value as MemoryCategory)}
          style={{
            padding: "10px 14px",
            borderRadius: 999,
            border: "1px solid rgba(255,253,249,0.34)",
            background: "rgba(56,20,10,0.28)",
            color: "var(--paper)",
            font: "400 13px var(--font-sans)",
          }}
        >
          {MEMORY_META.map((m) => (
            <option key={m.key} value={m.key} style={{ color: "#38281e" }}>
              {m.label}
            </option>
          ))}
        </select>
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={`Add something you want ${personaGender === "male" ? "him" : "her"} to remember…`}
          style={{
            flex: "1 1 200px",
            minWidth: 160,
            padding: "10px 18px",
            borderRadius: 999,
            border: "1px solid rgba(255,253,249,0.34)",
            background: "rgba(255,253,249,0.12)",
            color: "var(--paper)",
            font: "300 15px var(--font-sans)",
            outline: "none",
          }}
        />
        <button type="submit" className="os1-pill" disabled={!draft.trim()} style={{ opacity: draft.trim() ? 1 : 0.55 }}>
          Remember
        </button>
      </form>
    </div>
  );
}

export interface EcosystemDevice {
  device_id: string;
  name: string;
  type: string;
  ram_gb: number;
  status: string;
  capabilities: string[];
  endpoint_url?: string;
}

/**
 * Paper 16 — Device Ecosystem & Family Plan:
 * Instant 6-digit PIN pairing, zero-config LAN discovery, and pooled multi-device compute.
 */
export function EcosystemSurface({ config, onBack }: { config?: MaveConfig; onBack: () => void }) {
  const isPreview = typeof window !== "undefined" && window.location.hash.includes("preview=");
  const [devices, setDevices] = useState<EcosystemDevice[]>(() =>
    isPreview
      ? [
          {
            device_id: "node_primary_host",
            name: "Primary Host (MacBook)",
            type: "mac",
            ram_gb: 16.0,
            status: "online",
            capabilities: ["orchestrator", "primary_brain", "apple_vision", "keyboard_companion"],
          },
        ]
      : [],
  );
  const [activeModel, setActiveModel] = useState<string>(isPreview ? "Qwen 2.5 (Local MLX)" : "Checking active brain…");
  const [totalRam, setTotalRam] = useState<number | null>(isPreview ? 16.0 : null);
  const [loading, setLoading] = useState(!isPreview);
  const [pairingBusy, setPairingBusy] = useState(false);
  const [joiningBusy, setJoiningBusy] = useState(false);
  const [unpairingId, setUnpairingId] = useState<string | null>(null);
  const [pairingPin, setPairingPin] = useState<string | null>(null);
  const [pairingUrl, setPairingUrl] = useState<string | null>(null);
  const [joinPin, setJoinPin] = useState<string>("");
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const aliveRef = useRef(true);

  const fetchStatus = async () => {
    setLoading(true);
    try {
      const res = await fetch(`${apiBase(config)}/mave/cluster/status`, {
        headers: authHeaders(config),
      });
      if (!res.ok) {
        if (aliveRef.current) setStatusNotice(`Cluster status unavailable (${res.status}).`);
        return;
      }
      const data = await res.json();
      if (!aliveRef.current) return;
      if (Array.isArray(data.devices)) setDevices(data.devices);
      if (data.active_model) setActiveModel(data.active_model);
      if (typeof data.total_ram_gb === "number") setTotalRam(data.total_ram_gb);
    } catch {
      if (aliveRef.current) setStatusNotice("Could not reach cluster node.");
    } finally {
      if (aliveRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    aliveRef.current = true;
    if (!isPreview) {
      void fetchStatus();
    }
    return () => {
      aliveRef.current = false;
    };
  }, [config?.orchestratorUrl, config?.clientToken]);

  const generatePin = async () => {
    if (pairingBusy) return;
    setPairingBusy(true);
    try {
      const res = await fetch(`${apiBase(config)}/mave/cluster/pair/code`, {
        method: "POST",
        headers: authHeaders(config),
      });
      if (res.ok) {
        const data = await res.json();
        setPairingPin(data.pin);
        setPairingUrl(data.pair_url);
        setStatusNotice(`Pairing code ${data.pin} active for 15 minutes.`);
      } else {
        setStatusNotice(`Could not generate pairing code (${res.status}).`);
      }
    } catch {
      setStatusNotice("Could not connect to orchestrator.");
    } finally {
      setPairingBusy(false);
    }
  };

  const handleJoin = async (e: FormEvent) => {
    e.preventDefault();
    if (!joinPin.trim() || joiningBusy) return;
    setJoiningBusy(true);
    try {
      const res = await fetch(`${apiBase(config)}/mave/cluster/pair/verify`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({
          pin: joinPin.trim(),
          name: navigator.userAgent.includes("Mac") ? "Mac Companion" : "Desktop Client",
          device_type: "laptop",
        }),
      });
      const data = await res.json();
      if (res.ok && data.ok) {
        setStatusNotice(`Successfully joined ecosystem: ${data.ecosystem_name}`);
        setJoinPin("");
        void fetchStatus();
      } else {
        setStatusNotice(data.detail || data.error || "Pairing failed");
      }
    } catch {
      setStatusNotice("Failed to reach cluster node.");
    } finally {
      setJoiningBusy(false);
    }
  };

  const handleUnpair = async (deviceId: string) => {
    if (unpairingId) return;
    setUnpairingId(deviceId);
    try {
      const res = await fetch(`${apiBase(config)}/mave/cluster/pair/unpair`, {
        method: "POST",
        headers: authHeaders(config, true),
        body: JSON.stringify({ device_id: deviceId }),
      });
      const data = await res.json();
      if (res.ok && data.ok) {
        setStatusNotice("Device removed from cluster.");
        void fetchStatus();
      } else {
        setStatusNotice(data.detail || data.error || "Could not remove device.");
      }
    } catch {
      setStatusNotice("Failed to unpair device.");
    } finally {
      setUnpairingId(null);
    }
  };

  return (
    <div className="os1-surface-container" style={{ gridTemplateRows: "auto auto 1fr auto", gap: 16 }}>
      <div className="os1-surface-header">
        <div>
          <div className="os1-label" style={{ color: "var(--on-coral-dim)" }}>
            16 · Household Ecosystem · Family Plan
          </div>
          <h2 className="os1-surface-title">Every device, one unified MAVE</h2>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="os1-pill" disabled={loading} onClick={() => void fetchStatus()}>
            {loading ? "Scanning…" : "Refresh mesh"}
          </button>
          <button type="button" className="os1-pill" onClick={onBack}>
            Back to talking
          </button>
        </div>
      </div>

      {/* Cluster Overview Cards */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 240px), 1fr))", gap: 12 }}>
        <div className="os1-paper-card" style={{ padding: "16px 20px" }}>
          <div className="os1-mono" style={{ fontSize: 10, color: "var(--coral)" }}>
            ● POOLED COMPUTE
          </div>
          <div style={{ font: "400 22px/1.2 var(--font-sans)", color: "var(--ink)", marginTop: 6 }}>
            {totalRam !== null ? `${totalRam} GB Pooled RAM` : loading ? "Scanning mesh…" : "Mesh standby"}
          </div>
          <div style={{ fontSize: 12, color: "var(--ink-dim)", marginTop: 4 }}>
            {devices.length} {devices.length === 1 ? "device" : "devices"} connected on LAN mesh
          </div>
        </div>

        <div className="os1-paper-card" style={{ padding: "16px 20px" }}>
          <div className="os1-mono" style={{ fontSize: 10, color: "var(--teal)" }}>
            ● ACTIVE PRIMARY BRAIN
          </div>
          <div style={{ font: "400 18px/1.3 var(--font-sans)", color: "var(--ink)", marginTop: 6 }}>
            {activeModel}
          </div>
          <div style={{ fontSize: 12, color: "var(--ink-dim)", marginTop: 4 }}>
            Mobile-first architecture · Auto-escalates on complex tasks
          </div>
        </div>
      </div>

      {/* Devices List & Pairing Panel */}
      <div className="os1-scroll" style={{ display: "grid", gap: 14, alignContent: "start" }}>
        {devices.length === 0 && !loading ? (
          <div className="os1-glass" style={{ padding: 24, textAlign: "center" }}>
            <div style={{ font: "400 16px var(--font-sans)", color: "var(--paper)" }}>
              No cluster nodes discovered yet.
            </div>
            <div style={{ fontSize: 13, color: "var(--on-coral-dim)", marginTop: 6 }}>
              Generate a 6-digit PIN below to pair your phone, tablet, or secondary computer.
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 280px), 1fr))", gap: 12 }}>
            {devices.map((d) => (
              <div key={d.device_id} className="os1-paper-card" style={{ padding: "18px 20px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="os1-mono" style={{ fontSize: 11, color: "var(--teal)" }}>
                    ● {d.type.toUpperCase()}
                  </span>
                  <span
                    style={{
                      fontSize: 10,
                      padding: "3px 8px",
                      borderRadius: 999,
                      background: "rgba(16, 185, 129, 0.15)",
                      color: "#059669",
                    }}
                  >
                    {d.status}
                  </span>
                </div>
                <div style={{ font: "500 17px var(--font-sans)", color: "var(--ink)", marginTop: 6 }}>
                  {d.name}
                </div>
                <div className="os1-mono" style={{ fontSize: 11, color: "var(--ink-dim)", marginTop: 4 }}>
                  {d.ram_gb} GB RAM · {d.capabilities.slice(0, 3).join(", ")}
                </div>
                {d.device_id !== "node_primary_host" && (
                  <div style={{ marginTop: 10, display: "flex", justifyContent: "flex-end" }}>
                    <button
                      type="button"
                      className="os1-pill-ink"
                      disabled={unpairingId === d.device_id}
                      style={{ fontSize: 11, padding: "4px 10px" }}
                      onClick={() => void handleUnpair(d.device_id)}
                    >
                      {unpairingId === d.device_id ? "Removing…" : "Unpair"}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {/* Instant Pair Box */}
        <div
          className="os1-glass"
          style={{
            padding: "20px 24px",
            display: "grid",
            gap: 14,
            border: "1px dashed rgba(255,253,249,0.3)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
            <div>
              <div style={{ font: "500 18px var(--font-sans)", color: "var(--paper)" }}>
                Pair a Phone, Tablet, or Laptop
              </div>
              <div style={{ fontSize: 13, color: "var(--on-coral-dim)", marginTop: 2 }}>
                Scan QR or enter this 6-digit code on another device on your Wi-Fi:
              </div>
            </div>
            <button type="button" className="os1-pill" disabled={pairingBusy} onClick={() => void generatePin()}>
              {pairingBusy ? "Generating…" : pairingPin ? "Refresh Code" : "Show Pairing PIN"}
            </button>
          </div>

          {pairingPin && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: 16,
                padding: "16px",
                background: "rgba(0,0,0,0.25)",
                borderRadius: 14,
                flexWrap: "wrap",
              }}
            >
              <div
                style={{
                  font: "700 36px monospace",
                  letterSpacing: 8,
                  color: "var(--paper)",
                  background: "rgba(205,79,51,0.25)",
                  padding: "8px 24px",
                  borderRadius: 12,
                  border: "1px solid rgba(255,253,249,0.25)",
                }}
              >
                {pairingPin}
              </div>
              {pairingUrl && (
                <div style={{ fontSize: 12, color: "var(--paper)" }}>
                  Open on phone: <span style={{ textDecoration: "underline" }}>{pairingUrl}</span>
                </div>
              )}
            </div>
          )}

          {/* Join existing ecosystem input */}
          <form onSubmit={(e) => void handleJoin(e)} style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
            <span style={{ fontSize: 13, color: "var(--paper)" }}>Or join another MAVE cluster:</span>
            <input
              value={joinPin}
              onChange={(e) => setJoinPin(e.target.value)}
              placeholder="Enter 6-digit PIN"
              maxLength={6}
              style={{
                width: 140,
                padding: "8px 14px",
                borderRadius: 999,
                background: "rgba(255,253,249,0.15)",
                border: "1px solid rgba(255,253,249,0.3)",
                color: "var(--paper)",
                textAlign: "center",
                letterSpacing: 2,
                outline: "none",
              }}
            />
            <button type="submit" className="os1-pill" disabled={!joinPin.trim() || joiningBusy} style={{ opacity: !joinPin.trim() || joiningBusy ? 0.6 : 1 }}>
              {joiningBusy ? "Joining…" : "Join Cluster"}
            </button>
          </form>
        </div>
      </div>

      <div style={{ textAlign: "center", color: "var(--on-coral-dim)", fontSize: 13 }}>
        {statusNotice || "Auto-discovers devices on local Wi-Fi. All memories and skills sync seamlessly."}
      </div>
    </div>
  );
}
