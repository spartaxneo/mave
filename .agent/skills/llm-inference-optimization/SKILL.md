---
name: llm-inference-optimization
description: Hardware-aware LLM inference optimization playbook for Mave (inspired by squid5090). Use whenever adding, benchmarking, or serving a new local or remote LLM (chat, coding, reasoning) on Apple Silicon, NVIDIA CUDA, or CPU.
---

# LLM Inference Optimization Playbook (Mave)

Whenever Mave runs a new model (for coding, reasoning, vision, or chat) on any hardware, apply the four `squid5090` roofline principles through `os1_orchestrator.inference_optimizer.InferenceOptimizer`:

## 1. Persistent Server Over Cold Subprocess
- Never invoke one-shot Python subprocesses per turn in production.
- On **Apple Silicon (Metal)**: run `python -m mlx_lm server` (for MLX weights) or single-binary `llama-server -ngl 99` (for GGUF weights).
- On **NVIDIA CUDA / RTX 5090**: run `squid5090 serve` (if Inkling-2-Mini) or `llama-server -ngl 99` / `vllm` and connect via `QWEN_ENDPOINT_URL` or `cluster_mesh.py`.

## 2. Quantized KV Cache (Memory Bandwidth = Decode Speed)
Decode is memory-bandwidth bound. Shrink KV cache precision to fit more context in unified RAM / VRAM without hitting swap:
- **<= 8.5 GB RAM (e.g., M1 8 GB)**: 4-bit KV (`--kv-bits 4 --kv-group-size 64` in `mlx_lm`, or `--cache-type-k q4_0 --cache-type-v q4_0` in `llama-server`), `ctx_size=8192`.
- **16 GB+ RAM / VRAM**: 8-bit KV (`--kv-bits 8` / `q8_0` / `fp8` in `squid5090`), `ctx_size=16384–32768`.

## 3. Speculative Decoding + Prompt Lookup
Pair the target model with a tiny same-family draft model:
- `Qwen2.5-1.5B` / `3B` / `14B` -> `Qwen2.5-0.5B-Instruct`
- `Qwen2.5-Coder-*` -> `Qwen2.5-Coder-0.5B-Instruct` (`num_draft_tokens=6`, `temp=0.2` for coding)
- `Llama-3.*` -> `Llama-3.2-1B-Instruct`
- Pass `--draft-model` + `--num-draft-tokens` to `mlx_lm server`, or `-md` + `--draft-max` to `llama-server`.

## 4. Frozen Prefix KV Cache (`SOUL.md` / System Prompt)
Never re-prefill the static system prompt every turn:
- `mlx_lm server`: `--prompt-cache-size` & `--prompt-cache-bytes` (512MB on 8 GB, 1–2 GB on 16+ GB).
- `llama-server`: `--cache-reuse 256`.

## 5. Measure & Learn (Benchmark-Driven Quality)
Every live run logs `(model, task, backend, latency_ms, tok_per_sec, kv_bits, draft_model)` to `~/.mave/data/inference_ledger.jsonl` via `InferenceOptimizer.record_observation()`. `InferenceOptimizer.plan()` consults this ledger so future runs automatically reuse the fastest verified configuration.
