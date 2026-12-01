"""Verify voice worker & brain run cleanly with CosyVoice2 and zero Fish Audio keys."""

from __future__ import annotations

import os

from os1_voice.brain import Brain, persona
from os1_voice.config import Voice
from os1_voice.cosyvoice2_tts import CosyVoice2TTS
from os1_voice.local_stt import LocalWhisperSTT
from os1_voice.worker import make_stt, make_tts


def test_cosyvoice2_persona_and_default_adapters(monkeypatch):
    monkeypatch.delenv("FISH_API_KEY", raising=False)
    monkeypatch.setenv("OS1_VOICE_ENGINE", "cosyvoice2")

    p = persona("cosyvoice2")
    assert "CosyVoice 2" in p

    v = Voice(key="voice_1_warm", label="Voice I", reference_id="")
    tts = make_tts(v)
    stt = make_stt()

    assert isinstance(tts, CosyVoice2TTS)
    assert isinstance(stt, LocalWhisperSTT)


def test_brain_local_fallback_without_anthropic_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    b = Brain("cosyvoice2")
    assert b.engine == "cosyvoice2"
    assert not os.environ.get("ANTHROPIC_API_KEY")
