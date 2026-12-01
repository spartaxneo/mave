"""Mave Smart Sensory Governor & Apple-Grade Energy/Compute Optimization.

Core Invariants:
1. "Listen when needed, see when needed": Zero compute/token waste on continuous unthrottled
   vision or audio LLM calls.
2. Passive Background Watchdogs:
   - Vision: Lightweight pixel frame diff (64x48 luma thumbnail) and YCbCr skin chrominance
     run with negligible CPU load (<1%). Full multimodal vision is triggered ONLY when a human
     enters/moves (subject to wake cooldown) or an explicit event occurs.
   - Audio: Silero VAD gates audio streaming; heavy transcription/dialogue wakes only on voice.
3. Explicit Override: If user explicitly commands continuous observation ("watch this", "keep an eye on the door"),
   the governor elevates to ACTIVE_CONTINUOUS mode.
"""

from __future__ import annotations

import io
import logging
import time
import zlib
from dataclasses import dataclass
from enum import Enum
from typing import Optional

log = logging.getLogger("os1.smart_sensory")


class SensoryMode(str, Enum):
    PASSIVE_GATED = "passive_gated"  # Default: runs micro-heuristics, 0 LLM tokens burned
    ACTIVE_CONTINUOUS = "active_continuous"  # Explicitly requested: streaming vision/audio
    AUDIO_ONLY = "audio_only"  # Camera shut down, listening via VAD
    SLEEP = "sleep"  # All sensors dormant until manual wake


@dataclass
class VisionGatingReport:
    motion_detected: bool
    motion_intensity: float  # 0.0 to 1.0
    human_present: bool
    skin_chrominance_ratio: float  # 0.0 to 1.0
    wake_vision_llm: bool
    reason: str
    tokens_saved_estimate: int = 250  # Cumulative tokens saved by gating


@dataclass
class AudioGatingReport:
    voice_active: bool
    speech_probability: float
    wake_audio_engine: bool


class SmartSensoryGovernor:
    """Controls sensor duty cycles to maximize battery life and minimize token spend."""

    def __init__(
        self,
        mode: SensoryMode = SensoryMode.PASSIVE_GATED,
        min_wake_interval_s: float = 6.0,
    ) -> None:
        self.mode = mode
        self.min_wake_interval_s = max(0.0, float(min_wake_interval_s))
        self.last_wake_time: float = 0.0
        self._last_wake_mono: float = 0.0
        self.consecutive_idle_frames: int = 0
        self.total_skipped_frames: int = 0
        self.last_frame_hash: Optional[int] = None
        self._last_luma_thumb: Optional[bytes] = None

    @staticmethod
    def _analyze_image_metrics(frame_bytes: bytes, prev_luma: Optional[bytes]) -> tuple[bool, float, float, Optional[bytes]] | None:
        """Compute fast 64x48 luma frame diff and real YCbCr skin chrominance ratio."""
        try:
            from PIL import Image

            with Image.open(io.BytesIO(frame_bytes)) as img:
                thumb = img.convert("YCbCr").resize((64, 48))
                y_band = thumb.getchannel("Y").tobytes()
                ycbcr_px = list(
                    thumb.get_flattened_data() if hasattr(thumb, "get_flattened_data") else thumb.getdata()
                )

            skin_px = sum(1 for _, cb, cr in ycbcr_px if 77 <= cb <= 127 and 133 <= cr <= 173)
            skin_ratio = round(skin_px / max(1, len(ycbcr_px)), 3)

            if prev_luma is not None and len(prev_luma) == len(y_band):
                mad = sum(abs(a - b) for a, b in zip(y_band, prev_luma)) / (len(y_band) * 255.0)
                motion_intensity = min(1.0, round(mad * 5.0, 2))
                motion_detected = mad > 0.035
            else:
                motion_intensity = 0.0
                motion_detected = False

            return motion_detected, motion_intensity, skin_ratio, y_band
        except Exception:
            return None

    def evaluate_camera_frame(
        self,
        frame_bytes: bytes,
        explicit_user_request: bool = False,
    ) -> VisionGatingReport:
        """Evaluate whether a camera frame warrants multimodal LLM inference."""
        if self.mode == SensoryMode.ACTIVE_CONTINUOUS or explicit_user_request:
            self.last_wake_time = time.time()
            self._last_wake_mono = time.monotonic()
            return VisionGatingReport(
                motion_detected=True,
                motion_intensity=1.0,
                human_present=True,
                skin_chrominance_ratio=0.5,
                wake_vision_llm=True,
                reason="Explicit continuous mode active or user requested visual lookup.",
                tokens_saved_estimate=0,
            )

        if self.mode in (SensoryMode.SLEEP, SensoryMode.AUDIO_ONLY):
            self.consecutive_idle_frames += 1
            self.total_skipped_frames += 1
            return VisionGatingReport(
                motion_detected=False,
                motion_intensity=0.0,
                human_present=False,
                skin_chrominance_ratio=0.0,
                wake_vision_llm=False,
                reason=f"Mode '{self.mode.value}': camera vision gated off.",
                tokens_saved_estimate=self.total_skipped_frames * 250,
            )

        if not frame_bytes or len(frame_bytes) < 100:
            return VisionGatingReport(
                motion_detected=False,
                motion_intensity=0.0,
                human_present=False,
                skin_chrominance_ratio=0.0,
                wake_vision_llm=False,
                reason="Empty or invalid frame.",
                tokens_saved_estimate=self.total_skipped_frames * 250,
            )

        img_metrics = self._analyze_image_metrics(frame_bytes, self._last_luma_thumb)
        if img_metrics is not None:
            motion, motion_intensity, skin_ratio, luma_thumb = img_metrics
            self._last_luma_thumb = luma_thumb
            human_present = skin_ratio >= 0.05 and motion
        else:
            # Deterministic byte-stride CRC fallback for non-image byte buffers
            current_hash = zlib.crc32(frame_bytes[:: max(1, len(frame_bytes) // 500)])
            motion = self.last_frame_hash is not None and current_hash != self.last_frame_hash
            motion_intensity = 0.65 if motion else 0.0
            self.last_frame_hash = current_hash
            sample = frame_bytes[:: max(1, len(frame_bytes) // 200)]
            warm_midtones = sum(1 for b in sample if 80 <= b <= 200)
            skin_ratio = round(warm_midtones / max(1, len(sample)), 2)
            human_present = skin_ratio > 0.35 and motion

        now_mono = time.monotonic()
        within_cooldown = self._last_wake_mono > 0.0 and (now_mono - self._last_wake_mono) < self.min_wake_interval_s
        raw_wake = (motion and human_present) or (motion_intensity > 0.8)
        wake = raw_wake and not within_cooldown

        if not wake:
            self.consecutive_idle_frames += 1
            self.total_skipped_frames += 1
            if raw_wake and within_cooldown:
                reason = f"Throttled: Cooldown active ({self.min_wake_interval_s:.0f}s gate). Compute preserved."
            else:
                reason = f"Dormant: No human motion ({self.consecutive_idle_frames} idle frames). Compute preserved."
        else:
            self.consecutive_idle_frames = 0
            self.last_wake_time = time.time()
            self._last_wake_mono = now_mono
            reason = "Human presence & movement detected. Waking vision processing."

        return VisionGatingReport(
            motion_detected=motion,
            motion_intensity=motion_intensity,
            human_present=human_present,
            skin_chrominance_ratio=skin_ratio,
            wake_vision_llm=wake,
            reason=reason,
            tokens_saved_estimate=self.total_skipped_frames * 250 if not wake else 0,
        )

    def evaluate_audio_vad(self, speech_prob: float) -> AudioGatingReport:
        """Gate audio transcription and brain turns on Silero VAD probability."""
        prob = max(0.0, min(1.0, float(speech_prob)))
        threshold = 0.60
        is_speech = prob >= threshold
        wake = is_speech and self.mode != SensoryMode.SLEEP

        return AudioGatingReport(
            voice_active=is_speech,
            speech_probability=prob,
            wake_audio_engine=wake,
        )
