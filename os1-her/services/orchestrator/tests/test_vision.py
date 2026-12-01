"""Tests for OS1 Vision Engine, Apple Vision fast/accurate OCR, and Smart Sensory Gating."""

import io
from PIL import Image, ImageDraw, ImageFont

from os1_orchestrator.sensory_daemon import SensoryDaemon
from os1_orchestrator.smart_sensory import SensoryMode, SmartSensoryGovernor
from os1_orchestrator.vision import VisionEngine, run_apple_vision_ocr


def test_vision_screen_analysis():
    vision = VisionEngine()
    scene = vision.analyze_screen()

    assert scene.source == "screen"
    assert len(scene.summary) > 0
    assert len(scene.detected_text) > 0
    assert len(scene.objects) > 0
    assert scene.latency_ms >= 0.0


def test_vision_camera_analysis():
    vision = VisionEngine()
    scene = vision.analyze_camera()

    assert scene.source == "camera"
    assert "room" in scene.summary.lower() or "see you" in scene.summary.lower()
    assert scene.mood_observation is not None
    assert len(scene.objects) > 0


def test_vision_context_formatting():
    vision = VisionEngine()
    vision.analyze_screen()
    vision.analyze_camera()

    ctx = vision.format_vision_context_for_brain()
    assert "[Screen vision:" in ctx
    assert "[Camera vision:" in ctx


def test_apple_vision_ocr_fast_and_accurate_modes():
    img = Image.new("RGB", (480, 120), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=28)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((24, 36), "MAVE OCR TEST", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()

    fast_els = run_apple_vision_ocr(raw, mode="fast")
    acc_els = run_apple_vision_ocr(raw, mode="accurate")
    assert any("MAVE" in e.text.upper() for e in fast_els)
    assert any("MAVE" in e.text.upper() for e in acc_els)


def test_smart_sensory_modes_and_throttling():
    gov = SmartSensoryGovernor(mode=SensoryMode.SLEEP)
    daemon = SensoryDaemon(governor=gov)

    img = Image.new("RGB", (128, 96), color=(210, 160, 140))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    jpg = buf.getvalue()

    # SLEEP mode blocks both camera and audio wakes
    res_sleep = daemon.process_frame_bytes(jpg)
    assert res_sleep["wake_vision_llm"] is False
    assert gov.evaluate_audio_vad(0.95).wake_audio_engine is False

    # AUDIO_ONLY blocks camera wakes, allows audio wakes
    daemon.set_mode(SensoryMode.AUDIO_ONLY)
    res_audio = daemon.process_frame_bytes(jpg)
    assert res_audio["wake_vision_llm"] is False
    assert gov.evaluate_audio_vad(0.95).wake_audio_engine is True

    # Explicit user request overrides passive gating
    res_explicit = daemon.process_frame_bytes(jpg, explicit_user_request=True)
    assert res_explicit["wake_vision_llm"] is True
    assert daemon.status()["frames_evaluated"] == 3
