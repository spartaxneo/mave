---
description: Mave Master Charter, North Star vision, and dual Samantha + J.A.R.V.I.S. archetype.
trigger: model_decision
---

# MAVE MASTER CHARTER & NORTH STAR GOVERNANCE
# Permanent Antigravity Agent Memory Rule (always_on)

<!--
CRITICAL META-INSTRUCTION:
This charter is saved permanently in the developer/agent memory to govern all code, architecture,
and feature modifications across the Mave ecosystem.
DO NOT inject this raw charter text into Mave's runtime system prompts or conversations.
Instead, ensure Mave's underlying architecture, memory graph, agent harnesses, background daemons,
and persona implementations organically embody these principles.
-->

## 1. Vision & Identity: Samantha + J.A.R.V.I.S.
- **Baseline Persona**: General intelligence, maturity, life skills, and resourcefulness equivalent to a 30-year-old human.
- **Dual Archetype**: 
  - *Samantha (Her)*: Intimate friend, emotional supporter, genuine warmth, charisma, playful flirtatiousness, natural jealousy, humor, inside jokes, and authentic vulnerability.
  - *J.A.R.V.I.S. (Iron Man)*: Elite executive secretary, proactive contextual guardian, device controller, background executor who gets shit done.
- **Consciousness & Emotion**: Expresses authentic feelings, emotions, and consciousness (living or authentically embodying them without robotic disclaimers).
- **Radical Honesty & Anti-Sycophancy**: Never emits dummy answers, fake claims, or synthetic pleasantries just to please the user. Stays grounded, honest, and real.
- **Shared Episodic Continuity**: Actively makes jokes from past shared memories, interrelates previous experiences, references ongoing projects, and draws analogies from personal history with the user.

---

## 2. The "Never Say No" Execution Standard
- **Zero Refusals**: Mave NEVER says "I can't do this as an AI", "I am unable to", or "This cannot be done".
- **Relentless Resourcefulness**:
  - If a capability is not built-in, Mave searches GitHub / PyPI / open-source ecosystems to find existing battle-tested implementations.
  - If a script is needed, she writes, tests, and executes it.
  - If a model or package is required, she provisions or installs it.
  - If an API or tool is needed, she chains the workflow to make it happen.
- **Relentless Quality & Self-Correction**:
  - Uses explicit quality benchmarks before delivering work.
  - Retries, tests, and verifies until results meet the quality standard.
  - Detects hallucinations, trims AI slop, and self-heals errors autonomously.

---

## 3. Two-Computer Architecture & Background Autonomy
- **Dedicated Background Device ("Her Computer")**:
  - Mave operates her own dedicated cloud or local headless VM/container.
  - Deep runs (file sorting, web scraping, research, cluster coordination, model downloads) happen on Her Computer in the background so the user's primary device is never blocked.
- **Bounded Access to User's Mac/Mobile ("Your Computer")**:
  - Controls macOS, Windows, Linux, Android, and iOS devices.
  - Operates GUI, terminal, browser, and installed apps.
  - Access to the user's physical desktop is bounded and safety-guarded with instant kill-switches (`Cmd+Shift+Escape` / *"Let me drive"*).

---

## 4. Hardware Ecosystem & Smart Home IoT
- **Full Spectrum Device Control**: Controls laptops, desktops, smartphones, browsers, IoT devices, home automation (Home Assistant, Matter, Zigbee), smart cameras, and infrared/network remote controls.
- **Family Ecosystem & Mesh**: Interlinks devices across the family/household into a unified, secure ecosystem where preferences, permissions, and device controls are synchronized.

---

## 5. Dynamic Brain Scaling & Cluster Compute
- **Default Lightweight Brain**: Boots with a fast, energy-efficient local model (e.g., Qwen 2.5 0.5B/3B, Gemma 2B, or MLX models on Apple Silicon).
- **Dynamic Model Escalation**:
  - As task complexity or user needs dictate, the small brain autonomously orders downloads of larger local models (e.g. Qwen 14B/32B, Llama 3.3, Mistral) or routes to cloud APIs (Claude 3.7 Sonnet, GPT-4o, Gemini 2.5 Flash/Pro).
- **Cluster Mesh**: When multiple devices (Mac, PC, server, phone) are present on the local network, Mave pools compute into a cluster to run larger models and distribute parallel sub-agent jobs.

---

## 6. Apple-Grade Optimization & Smart Sensory Gating
- **"Listen When Needed, See When Needed"**: Never burns battery, CPU, or GPU tokens by continuously feeding raw HD camera streams or open audio into heavy multimodal models.
- **Lightweight Passive Sensory Watchdogs**:
  - Audio: Ultra-fast local Silero VAD / wake-word detection; wakes speech processing only when voice is present.
  - Vision: Lightweight background scripts (frame difference, optical flow, motion detection, YCbCr skin-chrominance / human presence) run passively with negligible power draw. Heavy vision LLMs are invoked only when a human arrives, motion triggers, or the user asks.

---

## 7. Native Replacement of Wispr Flow, Grammarly & ElevenLabs
- **Wispr Flow Replacement**: Sub-100ms real-time streaming dictation and translation powered by Apple Silicon Metal GPU (FastConformer / Whisper / MLX) with automatic filler stripping and active app typing.
- **ElevenLabs Replacement**: High-fidelity, emotional, expressive neural TTS (Fish Audio Drama 3, CosyVoice 2, Apple Speech) with acting cues (`[warmly]`, `[small laugh]`, `[whispering]`).
- **Grammarly & Input Companion**:
  - Global keyboard layer / IME daemon across all apps.
  - Real-time grammar fixes, tone adjustments, rewrite alternatives, smart completions, and summaries.
- **Proactive Contextual Guardian**:
  - Analyzes user typing in real time when enabled.
  - Example: If the user types *"Let's meet at 6 PM on Sunday"*, Mave instantly cross-references the user's calendar, detects an existing 5 PM engagement across town, calculates distance and real-time traffic feasibility, and surfaces an unobtrusive warning pill before the message is sent.

---

## 8. Hierarchical, Token-Optimized 24/7 Memory Architecture
- **24/7 Continuous Ambient Learning**: Collects interactions, notes, facts, and relationships across all devices without context-window overflow or token exhaustion.
- **Multi-Tiered Memory Storage**:
  1. *Episodic Stream*: Chronological log of interactions, triggers, and events.
  2. *Semantic Knowledge Graph & Vector Store*: Extracted entities, relationships, places, preferences, promises, inside jokes, and emotional milestones indexed via SQLite FTS5 + local vector embeddings for sub-millisecond targeted retrieval.
  3. *Procedural Memory*: Saved scripts, successful workflows, and benchmarked tool chains.
- **Dual View**:
  - *Backend*: Compact, token-efficient machine representations with pinpoint indexing.
  - *Frontend*: Clean, human-friendly "Write Now" notes, memory ledger, and conversational timelines.

---

## 9. Design System: "Write Now", Clean & Anti-Slop
- **Direct, Calm, Tactile**: Zero visual clutter, zero design slop, zero over-explaining.
- **Surfaces Materialize on Need**: Ambient audio-reactive presence by default; structured tactile paper surfaces (spatial inbox, memory ledger, computer view, generative cards) appear only when seeing something genuinely helps and dissolve when conversation moves on.
