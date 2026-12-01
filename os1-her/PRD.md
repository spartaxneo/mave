# MAVE Production-Readiness PRD (Ralph Loop)

## Global Constraints
- **Do NOT run Mave servers** (`run_mave.sh`, ports `9000`, `8787`, `7860`, `8080`) during implementation/auditing; keep all ports stopped until every module and UI flow is verified production-ready.
- **No Dummy Implementations**: Replace any hardcoded fake delays, stubbed buttons, placeholder mock UI actions, or silent no-ops with real working flows and honest error handling.
- **Charter Compliance**: Dual Samantha (*Her*) + J.A.R.V.I.S. (*Iron Man*) archetype, "Never Say No", Apple-grade sensory gating & optimization, zero raw charter text leaked into `SOUL.md` / runtime prompts, zero `"1.0"` branding (`MAVE` only).

## Acceptance Criteria

### R1 — Audio, Mic, VAD, STT & Onboarding Voice Reliability (`audio-voice`)
- [x] **No Mid-Greeting Cutoff**: Fixed false speaker-bleed barge-in timing (`1400ms` settle + `>=380ms` energy gate), `sound.fadeOutWake()`, non-blocking `playNeuralSpeech` resume + `HTMLAudioElement` Blob failover, and `700ms` WebSpeech non-speaking debounce.
- [x] **Always Hears & Understands**: Off-thread `AudioWorkletNode` (`mave-mic-processor`) with `ScriptProcessorNode` + single-utterance `MediaRecorder` backup, bounded VAD noise-floor anti-lockup (`vad.py` + `useMave.ts`), WebSpeech/Whisper dedup, onboarding-gated voice shortcuts, and MLX `_mlx_lock` GPU serialization + WAV/WebM/MP4 decoding in `asr_wispr_flow`.
- [x] **Expressive, Reliable TTS**: Shared Piper ONNX session cache, `OrderedDict` LRU, single-flight `_inflight` dedup, Edge semaphore + circuit breaker, exact onboarding phrase sync, and clean male/female persona persistence.
- [x] **Audio Tests Pass**: `test_onboarding.py`, `test_neural_tts.py`, `test_vad.py`, `test_cosyvoice2.py`, `test_wispr_flow.py` (`services/voice` 29 passed; orchestrator full 108 passed).

### R2 — Every Screen, Animation & Paper Surface (`ui-screens`)
- [x] **Clean Onboarding Screens**: `StartupSequence`, `Preflight` (auto-sizing single-line mic notice + auth folder picker), `Boot` (calm `thinking` wave with zero circle overlap, real progress & ETA, zero technical jargon), `Setup` & `Conversation` (strictly voice/chip-only, synced `SpokenLyricsView`), `Waking`, `Naming`.
- [x] **All Interactive Surfaces Functional & Non-Dummy**: `HomeSurface`, `InboxSurface`, `YourComputerSurface`, `HerComputerSurface` (token-authenticated screenshots & VNC WS + noVNC mount fix), `SwarmSurface`, `CanvasSurface`, `ConnectorsSurface`, `VoiceSurface`, `MemorySurface`, `EcosystemSurface`, `Modals` (`PendingActionModal`, `UndoToastBar`, `AmbientDock`, `RememberedShimmerBadge`).
- [x] **Resilience & Build**: WebGL/Canvas guards, cleanup on unmount, `AppErrorBoundary`, Blob CSP headers; `npm run typecheck` and `npm run build:web` pass with 0 errors.

### R3 — Core Brain, Optimization, Installer & Memory (`core-brain`)
- [x] **LLM Inference Optimization**: All 5 `llm-inference-optimization` rules verified across `local_brain_runtime.py`, `brain_qwen.py`, `brain_dual.py`, `inference_optimizer.py` (persistent `mlx_lm`/`llama-server`/`squid5090`, quantized KV cache, speculative draft stats gating, sanitized frozen `SOUL.md` prefix cache, `inference_ledger.jsonl`).
- [x] **Installer & Boot Performance**: Eliminated unawaited `_broadcast_progress` coroutine `RuntimeWarning`; real-time `compute_eta_seconds` + throughput tracking; fast boot skipping artificial sleeps when cached.
- [x] **24/7 Hierarchical Memory & Persona**: SQLite WAL + hybrid FTS5/cosine vector recall (`memory_vectors`) + `kg_edges` cleanup, `memory_distiller.py`, `director.py`, fail-closed auth & rate limiting in `app.py`, real `MediaRecorder` + token-auth `_STANDALONE_MOBILE_HTML`, `_spawn_bg` lifecycle management.

### R4 — Two-Computer Automation, Guardian, Smart Sensory & Ecosystem (`systems-ops`)
- [x] **Proactive Contextual Guardian & Dictation**: `guardian.py`, `calendar_traffic.py`, `keyboard_companion.py`, `wispr_flow.py`, `inkling.py`, `pills.py`, `cards.py`.
- [x] **Smart Sensory & Vision**: `vision.py` (autorelease pool + fast/accurate OCR), `smart_sensory.py` (luma diff & YCbCr skin chrominance), `sensory_daemon.py` (`SLEEP`/`AUDIO_ONLY` gating & offloaded loop).
- [x] **Automation & Ecosystem**: Injection-safe `mac_automation.py`, `mobile_automation.py`, `kiri_automation.py`, `browser_agent.py`, `swarm.py`, `tool_seeker.py`, `connectors.py`, `composio_client.py`, `iot_hub.py`, `cluster_mesh.py`.

### R5 — Full Regression Verification (`verifier`)
- [x] Full orchestrator test suite (`uv run pytest tests/ -v --tb=short -W error::RuntimeWarning`): `108 passed in 37.15s` (0 failures, 0 skipped, 0 `RuntimeWarning`s).
- [x] Voice service suite (`services/voice`): `29 passed in 3.79s`; `asr_wispr_flow` compiled cleanly.
- [x] UI (`npm run typecheck && npm run build:web`): 0 errors, 89 Vite modules built in `845ms`.
- [x] Static charter/stub/`1.0` audit clean; Mave ports `9000`/`8787`/`7860` closed and zero `mlx_lm` / Mave processes running.
