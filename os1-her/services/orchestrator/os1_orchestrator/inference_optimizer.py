"""Hardware-Aware LLM Inference Optimizer & Learning Ledger for Mave.

Inspired by squid5090's roofline-driven architecture (speculative drafting,
quantized KV cache, frozen prefix KV reuse, and measured benchmark ledgers),
generalized to optimize any LLM (chat, coding, reasoning) across Apple Silicon
(MLX / Metal), NVIDIA CUDA (llama.cpp / squid5090 / vLLM), and CPU nodes.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


DEFAULT_LEDGER_PATH = Path.home() / ".mave" / "data" / "inference_ledger.jsonl"

# Same-family draft model pairings for speculative decoding.
# Keys are lowercase substrings matched against the target model ID.
DRAFT_MODEL_CATALOG: list[tuple[str, dict[str, str]]] = [
    (
        "qwen2.5-coder",
        {
            "mlx": "mlx-community/Qwen2.5-Coder-0.5B-Instruct-4bit",
            "gguf": "Qwen2.5-Coder-0.5B-Instruct-Q4_K_M.gguf",
        },
    ),
    (
        "qwen2.5",
        {
            "mlx": "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
            "gguf": "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
        },
    ),
    (
        "qwen3",
        {
            "mlx": "mlx-community/Qwen3-0.6B-4bit",
            "gguf": "Qwen3-0.6B-Q4_K_M.gguf",
        },
    ),
    (
        "llama-3",
        {
            "mlx": "mlx-community/Llama-3.2-1B-Instruct-4bit",
            "gguf": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        },
    ),
]


@dataclass
class OptimizationPlan:
    model: str
    task: str  # "chat" | "coding" | "reasoning" | "general"
    backend: str  # "mlx_lm_server" | "llama_server" | "squid5090" | "ollama"
    kv_bits: int  # 4 | 8 | 16
    kv_cache_type: str  # "q4_0" | "q8_0" | "fp8" | "bf16"
    kv_group_size: int
    quantized_kv_start: int
    draft_model: Optional[str] = None
    num_draft_tokens: int = 4
    prompt_cache_size: int = 4
    prompt_cache_bytes: str = "512MB"
    prefill_step_size: int = 512
    ctx_size: int = 8192
    gpu_layers: int = 99
    temperature: float = 0.72
    source: str = "heuristic"  # "heuristic" | "learned_ledger"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class InferenceOptimizer:
    """Computes and learns optimal inference configs per (model, task, hardware)."""

    def __init__(self, ledger_path: Path | None = None) -> None:
        self.ledger_path = ledger_path or DEFAULT_LEDGER_PATH
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _infer_task_defaults(task: str) -> tuple[float, int]:
        """Return (temperature, num_draft_tokens) tuned for the task type."""
        t = task.lower().strip()
        if t == "coding":
            # Code has high token predictability -> longer speculative draft bursts
            return 0.2, 6
        if t == "reasoning":
            return 0.6, 5
        return 0.72, 4

    @staticmethod
    def find_draft_candidate(target_model: str, runtime_kind: str = "mlx") -> Optional[str]:
        """Pick a compatible smaller same-family draft model if target isn't already tiny."""
        low = target_model.lower()
        if any(tiny in low for tiny in ("0.5b", "0.6b", "1b-instruct")) and "1.5b" not in low:
            return None
        for substr, candidates in DRAFT_MODEL_CATALOG:
            if substr in low:
                cand = candidates.get(runtime_kind)
                if cand and cand.lower() != low:
                    return cand
        return None

    def load_ledger(self, limit: int = 200) -> list[dict[str, Any]]:
        """Read recent benchmark/telemetry records from the JSONL ledger."""
        if not self.ledger_path.exists():
            return []
        records: list[dict[str, Any]] = []
        try:
            with self.ledger_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return []
        return records[-limit:]

    def record_observation(
        self,
        *,
        model: str,
        task: str,
        backend: str,
        latency_ms: float,
        kv_bits: int = 4,
        draft_model: Optional[str] = None,
        tok_per_sec: Optional[float] = None,
        success: bool = True,
    ) -> dict[str, Any]:
        """Append a real measured inference observation to Mave's learning ledger."""
        entry = {
            "ts": round(time.time(), 3),
            "model": model,
            "task": task,
            "backend": backend,
            "latency_ms": round(latency_ms, 2),
            "tok_per_sec": round(tok_per_sec, 2) if tok_per_sec is not None else None,
            "kv_bits": kv_bits,
            "draft_model": draft_model,
            "success": success,
        }
        try:
            with self.ledger_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass
        return entry

    def _best_learned_entry(self, model: str, task: str) -> Optional[dict[str, Any]]:
        """Find fastest verified historical config for (model, task) in the ledger."""
        model_low = model.lower()
        matches = [
            r
            for r in self.load_ledger()
            if r.get("success")
            and r.get("model", "").lower() == model_low
            and r.get("task", "chat") == task
            and r.get("latency_ms", 0) > 0
        ]
        if not matches:
            return None
        # Prefer highest tok/s if recorded, otherwise lowest latency
        return min(
            matches,
            key=lambda r: (
                -(r.get("tok_per_sec") or 0.0),
                r.get("latency_ms", 999999.0),
            ),
        )

    def plan(
        self,
        *,
        model: str,
        total_ram_gb: float,
        has_metal: bool = False,
        has_cuda: bool = False,
        has_mlx: bool = False,
        has_llama_server: bool = False,
        task: str = "chat",
        is_gguf: bool = False,
        cached_checker: Optional[Any] = None,
    ) -> OptimizationPlan:
        """Build an OptimizationPlan tailored to hardware, model family, task, and learned ledger."""
        temp, draft_tokens = self._infer_task_defaults(task)
        notes: list[str] = []

        # 1. Select backend
        has_squid5090 = bool(has_cuda and shutil.which("squid5090"))
        if is_gguf and has_llama_server:
            backend = "llama_server"
        elif has_squid5090 and not is_gguf:
            backend = "squid5090"
        elif has_metal and has_mlx and not is_gguf:
            backend = "mlx_lm_server"
        elif has_llama_server:
            backend = "llama_server"
        elif has_mlx:
            backend = "mlx_lm_server"
        else:
            backend = "ollama"

        # 2. Memory-tiered KV cache & context sizing (squid5090-style roofline discipline)
        if total_ram_gb <= 8.5:
            kv_bits = 4
            kv_cache_type = "q4_0"
            prompt_cache_bytes = "512MB"
            prompt_cache_size = 4
            prefill_step_size = 512
            ctx_size = 8192
            notes.append("<=8.5GB RAM: 4-bit KV cache + 512MB prefix cache to prevent swap.")
        elif total_ram_gb <= 16.5:
            kv_bits = 8
            kv_cache_type = "fp8" if backend == "squid5090" else "q8_0"
            prompt_cache_bytes = "1GB"
            prompt_cache_size = 8
            prefill_step_size = 1024
            ctx_size = 16384
            notes.append("16GB tier: 8-bit KV cache for near-lossless KLD + 1GB prefix cache.")
        else:
            kv_bits = 8
            kv_cache_type = "fp8" if backend == "squid5090" else "q8_0"
            prompt_cache_bytes = "2GB"
            prompt_cache_size = 16
            prefill_step_size = 2048
            ctx_size = 32768
            notes.append("Workstation tier: 8-bit KV cache + 32K context + 2GB prefix cache.")

        # 3. Speculative draft model pairing
        runtime_kind = "gguf" if backend == "llama_server" else "mlx"
        draft_candidate = self.find_draft_candidate(model, runtime_kind=runtime_kind)
        draft_model: Optional[str] = None
        if draft_candidate:
            if cached_checker is None or cached_checker(draft_candidate):
                draft_model = draft_candidate
                notes.append(f"Speculative decoding enabled with draft={draft_candidate} (k={draft_tokens}).")
            else:
                notes.append(f"Draft candidate {draft_candidate} not cached locally; skipping speculative draft.")

        # 4. Check learned ledger for prior measured wins
        source = "heuristic"
        learned = self._best_learned_entry(model, task)
        if learned:
            source = "learned_ledger"
            if learned.get("kv_bits") in (4, 8, 16):
                kv_bits = int(learned["kv_bits"])
                kv_cache_type = {4: "q4_0", 8: ("fp8" if backend == "squid5090" else "q8_0"), 16: "f16"}.get(kv_bits, kv_cache_type)
            notes.append(
                f"Applied learned best config from ledger (backend={learned.get('backend')}, "
                f"latency={learned.get('latency_ms')}ms)."
            )

        gpu_layers = 99 if (has_metal or has_cuda) else 0

        return OptimizationPlan(
            model=model,
            task=task,
            backend=backend,
            kv_bits=kv_bits,
            kv_cache_type=kv_cache_type,
            kv_group_size=64,
            quantized_kv_start=256,
            draft_model=draft_model,
            num_draft_tokens=draft_tokens,
            prompt_cache_size=prompt_cache_size,
            prompt_cache_bytes=prompt_cache_bytes,
            prefill_step_size=prefill_step_size,
            ctx_size=ctx_size,
            gpu_layers=gpu_layers,
            temperature=temp,
            source=source,
            notes=notes,
        )

    @staticmethod
    def build_mlx_server_args(
        mlx_python: str | Path,
        model_arg: str,
        plan: OptimizationPlan,
        host: str = "127.0.0.1",
        port: int = 8080,
        draft_model_arg: Optional[str] = None,
    ) -> list[str]:
        """Construct non-deprecated `python -m mlx_lm server` CLI flags from OptimizationPlan."""
        cmd = [
            str(mlx_python),
            "-m",
            "mlx_lm",
            "server",
            "--model",
            model_arg,
            "--host",
            host,
            "--port",
            str(port),
            "--prompt-cache-size",
            str(plan.prompt_cache_size),
            "--prompt-cache-bytes",
            plan.prompt_cache_bytes,
            "--prefill-step-size",
            str(plan.prefill_step_size),
            "--kv-bits",
            str(plan.kv_bits),
            "--kv-group-size",
            str(plan.kv_group_size),
            "--quantized-kv-start",
            str(plan.quantized_kv_start),
            "--temp",
            str(plan.temperature),
        ]
        draft = draft_model_arg or plan.draft_model
        if draft:
            cmd.extend(["--draft-model", draft, "--num-draft-tokens", str(plan.num_draft_tokens)])
        return cmd

    @staticmethod
    def build_llama_server_args(
        llama_bin: str | Path,
        model_path: str,
        plan: OptimizationPlan,
        host: str = "127.0.0.1",
        port: int = 8081,
        draft_model_path: Optional[str] = None,
    ) -> list[str]:
        """Construct single-binary `llama-server` CLI flags (Metal/CUDA + KV quant + speculative)."""
        threads = max(2, min(8, (os.cpu_count() or 4)))
        cmd = [
            str(llama_bin),
            "-m",
            model_path,
            "--host",
            host,
            "--port",
            str(port),
            "-ngl",
            str(plan.gpu_layers),
            "-c",
            str(plan.ctx_size),
            "-t",
            str(threads),
            "--cache-type-k",
            plan.kv_cache_type,
            "--cache-type-v",
            plan.kv_cache_type,
            "--cache-reuse",
            "256",
        ]
        draft = draft_model_path or plan.draft_model
        if draft:
            cmd.extend(
                [
                    "-md",
                    draft,
                    "--draft-max",
                    str(plan.num_draft_tokens),
                ]
            )
        return cmd
