---
description: Mave workspace token conservation and lightweight sensory gating standards.
always_on: true
---

# MAVE WORKSPACE TOKEN OPTIMIZATION STANDARDS

1. **Output & Log Gating**:
   - Audio/VAD streams, model inference logs, and Python test runs must never be printed in raw unformatted streams. Pipe test outputs through `-q` or redirect full traces to temporary log files in `scratch/`.
   - Never print raw binary data, embeddings vectors, or base64 audio in agent context.

2. **Targeted Code Reads**:
   - For `read_file`, specify `StartLine` and `EndLine` for files >100 lines (e.g. Whisper engine, MLX runners, FastAPI routers).

3. **Autonomous Execution without Conversation Bloat**:
   - For routine single-component changes or benchmark runs, execute directly in 1–2 turns. Do not generate verbose intermediate status messages.
