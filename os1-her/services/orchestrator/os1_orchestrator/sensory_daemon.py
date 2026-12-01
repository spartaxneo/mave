"""Background Smart Sensory Watchdog Daemon.

Runs passively in `PASSIVE_GATED` mode by default:
- Evaluates lightweight camera/audio signals via `SmartSensoryGovernor` + Apple Vision faces.
- Keeps heavy vision/LLM models completely dormant (0 tokens burned) until motion + human arrival
  or Silero VAD speech triggers, OR user explicitly switches mode to `ACTIVE_CONTINUOUS`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Optional

from .smart_sensory import SensoryMode, SmartSensoryGovernor
from .vision import DetectedElement, VisionEngine, run_apple_vision_faces

log = logging.getLogger("os1.sensory_daemon")


class SensoryDaemon:
    """Continuous low-power background watchdog coordinating camera/mic gating."""

    def __init__(
        self,
        governor: SmartSensoryGovernor | None = None,
        vision: VisionEngine | None = None,
        hub: Any = None,
    ) -> None:
        self.governor = governor or SmartSensoryGovernor(mode=SensoryMode.PASSIVE_GATED)
        self.vision = vision or VisionEngine()
        self.hub = hub
        self._task: Optional[asyncio.Task[None]] = None
        self.running = False
        self.wake_events: int = 0
        self.frames_evaluated: int = 0
        self.last_wake_at: float = 0.0
        self.last_event_summary: str = "Dormant passive watch."
        self.poll_interval_s: float = 4.0
        self._last_file_mtime: float = 0.0

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        try:
            loop = asyncio.get_running_loop()
            self._task = loop.create_task(self._watch_loop())
        except RuntimeError:
            self.running = False

    def stop(self) -> None:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    def set_mode(self, mode: SensoryMode) -> dict[str, Any]:
        self.governor.mode = mode
        return self.status()

    def process_frame_bytes(self, frame_bytes: bytes, explicit_user_request: bool = False) -> dict[str, Any]:
        """Run lightweight motion/Apple Vision face check before allowing heavy Vision inference."""
        self.frames_evaluated += 1
        report = self.governor.evaluate_camera_frame(frame_bytes, explicit_user_request=explicit_user_request)

        if self.governor.mode in (SensoryMode.SLEEP, SensoryMode.AUDIO_ONLY) and not explicit_user_request:
            return {
                "mode": self.governor.mode.value,
                "motion_detected": False,
                "human_present": False,
                "faces_detected": 0,
                "wake_vision_llm": False,
                "reason": report.reason,
                "tokens_saved_estimate": report.tokens_saved_estimate,
                "scene_summary": None,
            }

        faces_count = 0
        face_elements: list[DetectedElement] = []
        if report.motion_detected or explicit_user_request:
            faces_count, face_elements = run_apple_vision_faces(frame_bytes)
            if faces_count > 0:
                report.human_present = True
                if self.governor.mode == SensoryMode.ACTIVE_CONTINUOUS or explicit_user_request:
                    report.wake_vision_llm = True
                else:
                    now_m = time.monotonic()
                    if (
                        self.governor._last_wake_mono == 0.0
                        or (now_m - self.governor._last_wake_mono) >= self.governor.min_wake_interval_s
                    ):
                        report.wake_vision_llm = True
                        self.governor._last_wake_mono = now_m

        scene_summary = None
        if report.wake_vision_llm:
            self.wake_events += 1
            self.last_wake_at = time.time()
            scene = self.vision.analyze_camera(frame_bytes, precomputed_faces=(faces_count, face_elements))
            scene_summary = scene.summary
            self.last_event_summary = scene.summary

        return {
            "mode": self.governor.mode.value,
            "motion_detected": report.motion_detected,
            "human_present": report.human_present or (faces_count > 0),
            "faces_detected": faces_count,
            "wake_vision_llm": report.wake_vision_llm,
            "reason": report.reason,
            "tokens_saved_estimate": report.tokens_saved_estimate,
            "scene_summary": scene_summary,
        }

    async def _watch_loop(self) -> None:
        """Low-overhead periodic watchdog inspecting latest modified camera buffer off-loop."""
        cam_candidates = (Path("/tmp/os1_camera_capture.jpg"), Path("/tmp/os1_camera_snapshot.jpg"))
        while self.running:
            try:
                if self.governor.mode not in (SensoryMode.SLEEP, SensoryMode.AUDIO_ONLY):
                    for p in cam_candidates:
                        if p.exists():
                            st = p.stat()
                            age = time.time() - st.st_mtime
                            if st.st_size > 100 and age < 15.0 and st.st_mtime > self._last_file_mtime:
                                self._last_file_mtime = st.st_mtime
                                raw = await asyncio.to_thread(p.read_bytes)
                                res = await asyncio.to_thread(self.process_frame_bytes, raw)
                                if res["wake_vision_llm"] and self.hub is not None:
                                    await self.hub.broadcast({"type": "sensory_wake", **res})
                            break
                await asyncio.sleep(self.poll_interval_s)
            except asyncio.CancelledError:
                break
            except Exception as err:
                log.debug("Sensory daemon loop note: %s", err)
                await asyncio.sleep(self.poll_interval_s)

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "mode": self.governor.mode.value,
            "wake_events": self.wake_events,
            "frames_evaluated": self.frames_evaluated,
            "last_wake_at": self.last_wake_at,
            "idle_frames_skipped": self.governor.total_skipped_frames,
            "tokens_saved_estimate": self.governor.total_skipped_frames * 250,
            "last_event_summary": self.last_event_summary,
        }
