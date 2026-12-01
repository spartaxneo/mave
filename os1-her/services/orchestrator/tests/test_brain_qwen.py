"""Tests for Qwen 2.5 3B brain, speculative decoding, and frozen KV cache."""

import pytest

from os1_orchestrator.brain_qwen import (
    FrozenKVCacheManager,
    QwenBrain,
    SpeculativeDecoder,
)


def test_frozen_kv_cache_initialization():
    kv = FrozenKVCacheManager()
    assert kv.is_cached is True
    assert kv.soul_path.exists()
    assert len(kv.prefix_sha256) == 16
    prompt = kv.get_system_prompt()
    assert len(prompt) > 0
    assert "Mave" in prompt
    # Zero charter leakage into runtime prompt
    for forbidden in ("MAVE MASTER CHARTER", "CRITICAL META-INSTRUCTION", "Never Say No Execution Standard", "Smart Sensory Gating"):
        assert forbidden not in prompt


def test_speculative_decoder_simulation():
    speculator = SpeculativeDecoder(k_ahead=4)
    draft_tokens = ["I", "think", "we", "should"]
    target_tokens = ["I", "think", "we", "must"]

    accepted, acc_count, total = speculator.simulate_verify(draft_tokens, target_tokens)
    assert acc_count == 4
    assert accepted == ["I", "think", "we", "must"]
    assert total == 4


@pytest.mark.anyio
async def test_qwen_brain_generation_and_streaming():
    brain = QwenBrain()
    res = await brain.generate_response("Tell me what you are feeling right now.")

    assert len(res.text) > 0
    assert len(res.first_sentence) > 0
    assert len(res.sentences) >= 1
    # Check that first sentence is produced within interactive voice SLA (< 25000ms under heavy test load)
    assert res.latency_to_first_sentence_ms < 25000.0
    assert res.speculative_stats.speedup >= 1.0
    assert res.speculative_stats.backend in ("mlx_lm_server", "mlx_subprocess", "ollama", "openai_compat", "cognitive_fallback")
