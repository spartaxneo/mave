"""Tests for InferenceOptimizer (squid5090-inspired optimization & learning ledger)."""

from pathlib import Path

from os1_orchestrator.inference_optimizer import InferenceOptimizer
from os1_orchestrator.local_brain_runtime import LocalBrainRuntime


def test_8gb_apple_silicon_plan_uses_4bit_kv_and_prefix_cache(tmp_path: Path):
    opt = InferenceOptimizer(ledger_path=tmp_path / "ledger.jsonl")
    plan = opt.plan(
        model="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        total_ram_gb=8.0,
        has_metal=True,
        has_mlx=True,
        task="chat",
        cached_checker=lambda m: "0.5b" in m.lower(),
    )
    assert plan.backend == "mlx_lm_server"
    assert plan.kv_bits == 4
    assert plan.kv_cache_type == "q4_0"
    assert plan.prompt_cache_bytes == "512MB"
    assert plan.draft_model == "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
    assert plan.num_draft_tokens == 4

    args = opt.build_mlx_server_args("/usr/bin/python3", "/models/qwen1.5b", plan)
    assert args[:4] == ["/usr/bin/python3", "-m", "mlx_lm", "server"]
    assert "--kv-bits" in args and "4" in args
    assert "--prompt-cache-bytes" in args and "512MB" in args
    assert "--draft-model" in args


def test_coding_task_tunes_temp_and_longer_speculative_burst(tmp_path: Path):
    opt = InferenceOptimizer(ledger_path=tmp_path / "ledger.jsonl")
    plan = opt.plan(
        model="Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
        total_ram_gb=24.0,
        has_cuda=True,
        has_llama_server=True,
        task="coding",
        is_gguf=True,
        cached_checker=lambda _: True,
    )
    assert plan.backend == "llama_server"
    assert plan.kv_bits == 8
    assert plan.kv_cache_type == "q8_0"
    assert plan.temperature == 0.2
    assert plan.num_draft_tokens == 6
    assert plan.draft_model == "Qwen2.5-Coder-0.5B-Instruct-Q4_K_M.gguf"

    args = opt.build_llama_server_args("/usr/local/bin/llama-server", "/models/coder.gguf", plan)
    assert "-ngl" in args and "99" in args
    assert "--cache-type-k" in args and "q8_0" in args
    assert "--cache-reuse" in args
    assert "-md" in args and "--draft-max" in args and "6" in args


def test_ledger_learning_reuses_fastest_verified_config(tmp_path: Path):
    ledger = tmp_path / "ledger.jsonl"
    opt = InferenceOptimizer(ledger_path=ledger)
    opt.record_observation(
        model="mlx-community/Qwen2.5-3B-Instruct-4bit",
        task="coding",
        backend="mlx_lm_server",
        latency_ms=420.0,
        tok_per_sec=48.5,
        kv_bits=8,
    )
    plan = opt.plan(
        model="mlx-community/Qwen2.5-3B-Instruct-4bit",
        total_ram_gb=8.0,
        has_metal=True,
        has_mlx=True,
        task="coding",
    )
    assert plan.source == "learned_ledger"
    assert plan.kv_bits == 8


def test_local_brain_runtime_optimize_for_model(tmp_path: Path):
    rt = LocalBrainRuntime(models_dir=tmp_path)
    plan = rt.optimize_for_model(task="coding")
    assert plan.temperature == 0.2
    assert plan.num_draft_tokens == 6
    assert plan.kv_bits in (4, 8)


def test_runtime_records_real_tok_per_sec_telemetry(tmp_path: Path, monkeypatch):
    import asyncio

    ledger = tmp_path / "ledger.jsonl"
    rt = LocalBrainRuntime(models_dir=tmp_path)
    rt.optimizer = InferenceOptimizer(ledger_path=ledger)

    monkeypatch.setattr(rt, "is_mlx_server_alive", lambda: True)
    monkeypatch.setattr(
        rt,
        "_query_openai_compat_detailed",
        lambda *args, **kwargs: ("print('ok')", 42),
    )

    res = asyncio.run(rt.generate("write code", "You are Mave", task="coding"))
    assert res is not None
    assert res.backend == "mlx_lm_server"
    records = rt.optimizer.load_ledger()
    assert len(records) == 1
    assert records[0]["task"] == "coding"
    assert records[0]["tok_per_sec"] is not None and records[0]["tok_per_sec"] > 0
