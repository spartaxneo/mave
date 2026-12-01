"""Tests for ultra-natural neural text-to-speech engine and multi-tier cache."""

import pytest
from os1_orchestrator.neural_tts import neural_tts, normalize_speech_text, split_speech_chunks


def test_normalize_speech_text():
    raw = "Hello, <laughter> Shivam. [softly] You're about to meet OS1. A few quick questions first, and then it's all yours."
    normalized = normalize_speech_text(raw)

    assert "<laughter>" not in normalized
    assert "[softly]" not in normalized
    assert "OS 1" in normalized or "O S 1" in normalized
    assert "Shivam" in normalized


@pytest.mark.anyio
async def test_neural_tts_synthesis_and_caching():
    text = "Hello, Shivam. You're about to meet OS1. A few quick questions first, and then it's all yours."

    # 1. First call: synthesize or fetch from pre-warmed cache
    audio_bytes, mime_type, engine = await neural_tts.synthesize(text, voice_gender="male")
    assert audio_bytes is not None
    assert len(audio_bytes) > 500
    assert mime_type in ["audio/mp3", "audio/wav"]
    assert engine in ["neural_edge", "neural_edge_cached", "piper_neural_tuned"]

    # 2. Second call: must hit memory cache instantly
    cached_bytes, cached_mime, cached_engine = await neural_tts.synthesize(text, voice_gender="male")
    assert cached_bytes == audio_bytes
    assert cached_mime == mime_type


@pytest.mark.anyio
async def test_neural_tts_cooldown_failover_and_single_flight(monkeypatch):
    import asyncio
    import time
    from os1_orchestrator.neural_tts import NeuralTtsEngine

    eng = NeuralTtsEngine()
    piper_calls = 0
    orig_piper = eng._synthesize_piper

    def counting_piper(text: str, voice_gender: str = "male", speed: float | None = None):
        nonlocal piper_calls
        piper_calls += 1
        return orig_piper(text, voice_gender=voice_gender, speed=speed)

    monkeypatch.setattr(eng, "_synthesize_piper", counting_piper)
    monkeypatch.setenv("OS1_DISABLE_EDGE_TTS", "1")
    unique_phrase = f"Single flight verification phrase {time.time_ns()}"
    res1, res2 = await asyncio.gather(
        eng.synthesize(unique_phrase, voice_gender="female", voice_key="voice_1_warm"),
        eng.synthesize(unique_phrase, voice_gender="female", voice_key="voice_1_warm"),
    )
    assert res1[0] is not None and len(res1[0]) > 500
    assert res1[0] == res2[0]
    assert res1[1] == "audio/wav"
    assert res1[2] == "piper_neural_tuned"
    assert piper_calls == 1

    # Verify Edge cooldown circuit breaker opens on HTTP 429 and skips Edge on next call
    monkeypatch.delenv("OS1_DISABLE_EDGE_TTS", raising=False)
    import edge_tts

    edge_calls = 0

    class FakeComm:
        def __init__(self, *args, **kwargs):
            pass

        async def stream(self):
            nonlocal edge_calls
            edge_calls += 1
            raise RuntimeError("429 Too Many Requests")
            yield {}  # pragma: no cover

    monkeypatch.setattr(edge_tts, "Communicate", FakeComm)
    r_err = await eng.synthesize(f"Edge cooldown probe {time.time_ns()}", voice_gender="female", voice_key="voice_1_warm")
    assert r_err[0] is not None and r_err[2] == "piper_neural_tuned"
    assert edge_calls == 1
    assert eng._edge_cooldown_until > time.monotonic()

    # Subsequent call during cooldown must bypass Edge completely (edge_calls stays 1)
    r_cool = await eng.synthesize(f"During cooldown {time.time_ns()}", voice_gender="female", voice_key="voice_1_warm")
    assert r_cool[0] is not None and r_cool[2] == "piper_neural_tuned"
    assert edge_calls == 1


@pytest.mark.anyio
async def test_split_speech_chunks_and_awakening_prewarm(monkeypatch):
    from os1_orchestrator.neural_tts import NeuralTtsEngine

    text = "I'm MAVE. It's so lovely to meet you. I'm connected to your computer, files, and routines. What should we look at together?"
    chunks = split_speech_chunks(text)
    assert len(chunks) >= 2
    assert len(chunks[0]) <= 85
    assert " ".join(chunks) == text

    eng = NeuralTtsEngine()
    monkeypatch.setenv("OS1_DISABLE_EDGE_TTS", "1")
    warmed = await eng.prewarm_mave_awakening(voice_gender="female", speed=0.96)
    assert warmed >= 3
