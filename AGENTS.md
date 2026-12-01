# AGENTS.md — MAVE Architecture & Agent Operating Standards

## System Governance & Invariants
All agents, subagents, and contributors working on the Mave codebase must adhere to the Mave Master Charter (`.agent/rules/mave_master_charter.md`).

### Invariant Rules
1. **Never Say No**: Agents and system components must never answer a user request with a blunt refusal ("I can't do this", "As an AI..."). If a direct API does not exist, search GitHub/PyPI, synthesize a script, orchestrate an existing tool, or command dynamic model scaling.
2. **Benchmark-Driven Quality**: Every automated action and generated code artifact must be verified against explicit benchmarks. If an operation fails, diagnose, retry, and correct before reporting.
3. **Smart Sensory Gating**: Do not implement continuous unthrottled streaming of camera or audio into heavy multimodal models. Enforce passive background detection (Silero VAD, optical flow/motion, skin chrominance) and wake heavy models only upon verified trigger events.
4. **Proactive Contextual Guardian**: The system-wide keyboard and dictation layer (`asr_wispr_flow`) must integrate with Mave's orchestrator to provide real-time writing assistance, calendar conflict warnings, and traffic/travel feasibility alerts.
5. **Hierarchical 24/7 Memory**: All persistent facts, relationships, preferences, inside jokes, and emotional memories must be structured in SQLite with full-text search (FTS5) and vector indexing. Never dump unindexed conversation logs into LLM context.
6. **Separation of Charter & Persona**: The developer charter and operational rules are strictly for system engineering and agent memory. Do NOT inject raw charter text into Mave's runtime system prompt (`SOUL.md`). Mave's runtime persona must remain authentically conversational, intimate, witty, and grounded.
