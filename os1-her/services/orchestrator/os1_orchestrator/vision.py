"""OS1 Vision Engine: Real Apple Silicon Neural Engine OCR, Face/Human Detection & Scene Analysis.

Provides:
1. Real Desktop Screen OCR & UI Element Bounding Boxes (Apple Vision VNRecognizeTextRequest fast/accurate)
2. Real Camera Face & Human Detection (Apple Vision VNDetectFaceRectanglesRequest + downsampled YCbCr)
3. Optional VLM Escalation (Ollama qwen2.5vl/llava when running, cached probe)
4. Grounded visual context injection into Mave's primary brain
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("os1.vision")


@dataclass
class DetectedElement:
    text: str
    ymin: float
    xmin: float
    ymax: float
    xmax: float
    confidence: float


@dataclass
class VisualScene:
    source: str  # "screen" or "camera"
    summary: str
    detected_text: list[str] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)
    elements: list[DetectedElement] = field(default_factory=list)
    mood_observation: str | None = None
    timestamp: float = field(default_factory=time.time)
    latency_ms: float = 0.0


def _run_accurate_ocr_bounded(image_bytes: bytes, timeout_s: float = 4.0) -> list[DetectedElement]:
    """Run VNRequestTextRecognitionLevelAccurate in a timeout-guarded worker so XPC/ANE stalls cannot hang."""
    helper = (
        "import json, sys, Vision\n"
        "from Foundation import NSData\n"
        "raw = sys.stdin.buffer.read()\n"
        "ns = NSData.dataWithBytes_length_(raw, len(raw))\n"
        "req = Vision.VNRecognizeTextRequest.alloc().init()\n"
        "req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)\n"
        "req.setUsesLanguageCorrection_(False)\n"
        "h = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns, None)\n"
        "ok, _ = h.performRequests_error_([req], None)\n"
        "out = []\n"
        "if ok and req.results():\n"
        "    for obs in req.results():\n"
        "        c = obs.topCandidates_(1)\n"
        "        if not c: continue\n"
        "        t = str(c[0].string()).strip()\n"
        "        if not t: continue\n"
        "        b = obs.boundingBox()\n"
        "        out.append({'text': t, 'xmin': max(0.0, round(float(b.origin.x), 3)), "
        "'xmax': min(1, round(float(b.origin.x + b.size.width), 3)), "
        "'ymax': min(1, round(1 - float(b.origin.y), 3)), "
        "'ymin': max(0.0, round(1 - float(b.origin.y + b.size.height), 3)), "
        "'confidence': round(float(c[0].confidence()), 3)})\n"
        "sys.stdout.write(json.dumps(out))\n"
    )
    try:
        res = subprocess.run(
            [sys.executable, "-c", helper],
            input=image_bytes,
            capture_output=True,
            timeout=timeout_s,
        )
        if res.returncode == 0 and res.stdout:
            items = json.loads(res.stdout.decode("utf-8"))
            return [DetectedElement(**item) for item in items]
    except Exception as err:
        log.debug("Bounded accurate OCR fell back to fast mode: %s", err)
    return []


def run_apple_vision_ocr(image_bytes: bytes, mode: str = "auto") -> list[DetectedElement]:
    """Run hardware-accelerated Apple Neural Engine OCR on raw image bytes.

    Args:
        image_bytes: Raw image bytes (PNG/JPEG/TIFF).
        mode: "fast", "accurate" (timeout-guarded with fast fallback), or "auto" (sub-second fast).
    """
    if not image_bytes:
        return []
    m = mode.lower().strip()
    if m == "accurate":
        acc = _run_accurate_ocr_bounded(image_bytes, timeout_s=4.0)
        if acc:
            return acc

    try:
        import objc
        import Vision
        from Foundation import NSData

        with objc.autorelease_pool():
            ns_data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
            req = Vision.VNRecognizeTextRequest.alloc().init()
            req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast)
            req.setUsesLanguageCorrection_(False)
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns_data, None)
            ok, _ = handler.performRequests_error_([req], None)
            results = list(req.results()) if (ok and req.results()) else []
            if not results:
                return []

            elements: list[DetectedElement] = []
            for obs in results:
                cands = obs.topCandidates_(1)
                if not cands:
                    continue
                text = str(cands[0].string()).strip()
                if not text:
                    continue
                box = obs.boundingBox()
                xmin = round(float(box.origin.x), 3)
                xmax = round(float(box.origin.x + box.size.width), 3)
                ymax = round(float(1.0 - box.origin.y), 3)
                ymin = round(float(1.0 - (box.origin.y + box.size.height)), 3)
                elements.append(
                    DetectedElement(
                        text=text,
                        ymin=max(0.0, ymin),
                        xmin=max(0.0, xmin),
                        ymax=min(1.0, ymax),
                        xmax=min(1.0, xmax),
                        confidence=round(float(cands[0].confidence()), 3),
                    )
                )
            return elements
    except Exception as err:
        log.debug("Apple Vision OCR fallback note: %s", err)
        return []


def run_apple_vision_faces(image_bytes: bytes) -> tuple[int, list[DetectedElement]]:
    """Detect faces on raw image bytes via Apple Vision VNDetectFaceRectanglesRequest."""
    if not image_bytes:
        return 0, []
    try:
        import objc
        import Vision
        from Foundation import NSData

        with objc.autorelease_pool():
            ns_data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
            req = Vision.VNDetectFaceRectanglesRequest.alloc().init()
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns_data, None)
            ok, _ = handler.performRequests_error_([req], None)
            if not ok:
                return 0, []

            faces: list[DetectedElement] = []
            for idx, obs in enumerate(req.results() or []):
                box = obs.boundingBox()
                xmin = round(float(box.origin.x), 3)
                xmax = round(float(box.origin.x + box.size.width), 3)
                ymax = round(float(1.0 - box.origin.y), 3)
                ymin = round(float(1.0 - (box.origin.y + box.size.height)), 3)
                faces.append(
                    DetectedElement(
                        text=f"face_{idx + 1}",
                        ymin=max(0.0, ymin),
                        xmin=max(0.0, xmin),
                        ymax=min(1.0, ymax),
                        xmax=min(1.0, xmax),
                        confidence=round(float(obs.confidence()), 3),
                    )
                )
            return len(faces), faces
    except Exception as err:
        log.debug("Apple Vision face detection note: %s", err)
        return 0, []


class VisionEngine:
    """Multimodal vision perception engine for OS1."""

    def __init__(self) -> None:
        self.last_screen_scene: VisualScene | None = None
        self.last_camera_scene: VisualScene | None = None
        self._ollama_cache: tuple[float, str | None] | None = None

    def capture_screen_macos(self, output_path: str | None = None) -> bytes | None:
        """Capture active macOS screen using native screencapture utility."""
        if not shutil.which("screencapture"):
            return None

        cleanup = False
        target_path = output_path
        if not target_path:
            cleanup = True
            with tempfile.NamedTemporaryFile(prefix="mave_vis_", suffix=".jpg", delete=False) as tf:
                target_path = tf.name

        try:
            res = subprocess.run(
                ["screencapture", "-x", "-t", "jpg", target_path],
                capture_output=True,
                timeout=5,
            )
            p = Path(target_path)
            if res.returncode == 0 and p.exists() and p.stat().st_size > 0:
                return p.read_bytes()
        except Exception as err:
            log.warning("macOS screencapture failed: %s", err)
        finally:
            if cleanup and target_path:
                try:
                    Path(target_path).unlink(missing_ok=True)
                except Exception:
                    pass
        return None

    def _detect_ollama_vlm(self) -> str | None:
        if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("OS1_ALLOW_OLLAMA_IN_TEST"):
            return None
        now = time.monotonic()
        if self._ollama_cache and (now - self._ollama_cache[0]) < 30.0:
            return self._ollama_cache[1]
        vlm: str | None = None
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
            with urllib.request.urlopen(req, timeout=0.4) as resp:
                tags = [m.get("name", "") for m in json.loads(resp.read().decode()).get("models", [])]
            vlm = next((m for m in tags if any(v in m.lower() for v in ("vl", "llava", "moondream"))), None)
        except Exception:
            vlm = None
        self._ollama_cache = (now, vlm)
        return vlm

    def _try_ollama_vlm(self, raw_bytes: bytes, prompt: str) -> str | None:
        """Use local Ollama vision model (e.g., qwen2.5vl / llava) if running."""
        vlm = self._detect_ollama_vlm()
        if not vlm:
            return None
        try:
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            payload = {"model": vlm, "prompt": prompt, "images": [b64], "stream": False}
            req_gen = urllib.request.Request(
                "http://127.0.0.1:11434/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_gen, timeout=10.0) as resp_gen:
                return json.loads(resp_gen.read().decode()).get("response", "").strip() or None
        except Exception:
            return None

    @staticmethod
    def _decode_image_bytes(image_data: bytes | str | None) -> bytes | None:
        if isinstance(image_data, str) and image_data:
            try:
                return base64.b64decode(image_data.split(",")[-1])
            except Exception:
                return None
        if isinstance(image_data, bytes):
            return image_data
        return None

    def analyze_screen(self, image_data: bytes | str | None = None, ocr_mode: str = "auto") -> VisualScene:
        """Analyze desktop screen using native frontmost inspection + real Apple Vision OCR."""
        t0 = time.perf_counter()

        raw_bytes = self._decode_image_bytes(image_data)
        if not raw_bytes:
            raw_bytes = self.capture_screen_macos()

        active_app = "Desktop / Mave"
        active_window = ""
        try:
            from .mac_automation import mac_automation

            front = mac_automation.get_frontmost_app()
            if front.get("app") and front["app"] != "Unknown":
                active_app = front["app"]
                active_window = front.get("window", "")
        except Exception:
            if shutil.which("osascript"):
                script = (
                    'tell application "System Events"\n'
                    "set fp to first process whose frontmost is true\n"
                    'set w to ""\n'
                    "try\nset w to name of window 1 of fp\nend try\n"
                    'return (name of fp) & "|||" & w\n'
                    "end tell"
                )
                try:
                    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=2)
                    if res.returncode == 0 and res.stdout.strip():
                        parts = res.stdout.strip().split("|||", 1)
                        active_app = parts[0].strip() or active_app
                        active_window = parts[1].strip() if len(parts) > 1 else ""
                except Exception:
                    pass

        elements = run_apple_vision_ocr(raw_bytes, mode=ocr_mode) if raw_bytes else []
        ocr_lines = [e.text for e in elements[:30]]

        detected_text = [active_app]
        if active_window:
            detected_text.append(active_window)
        detected_text.extend(ocr_lines[:15])

        vlm_summary = (
            self._try_ollama_vlm(raw_bytes, "Briefly describe what the user is looking at on this screen.")
            if raw_bytes
            else None
        )
        if vlm_summary:
            summary = vlm_summary
        else:
            ocr_preview = "; ".join(ocr_lines[:6])
            win_part = f" ('{active_window}')" if active_window else ""
            if ocr_preview:
                summary = f"You have '{active_app}'{win_part} in focus. Visible text includes: {ocr_preview}."
            else:
                summary = f"You have '{active_app}'{win_part} in focus."

        elapsed = (time.perf_counter() - t0) * 1000.0
        scene = VisualScene(
            source="screen",
            summary=summary,
            detected_text=detected_text,
            objects=["Window", "Display"] + ([f"{len(elements)} OCR regions"] if elements else []),
            elements=elements,
            latency_ms=round(elapsed, 2),
        )
        self.last_screen_scene = scene
        return scene

    def analyze_camera(
        self,
        image_data: bytes | str | None = None,
        precomputed_faces: tuple[int, list[DetectedElement]] | None = None,
    ) -> VisualScene:
        """Analyze camera feed with Apple Vision face detection + downsampled Pillow luminance/chrominance."""
        t0 = time.perf_counter()

        raw_bytes = self._decode_image_bytes(image_data)
        if not raw_bytes:
            for candidate_path in ("/tmp/os1_camera_capture.jpg", "/tmp/os1_camera_snapshot.jpg"):
                p = Path(candidate_path)
                if p.exists() and p.stat().st_size > 0:
                    raw_bytes = p.read_bytes()
                    break

        width, height = 1280, 720
        light_desc = "gentle ambient room lighting"
        color_tone = "warm ambient room tones"
        objects = ["Camera Viewport"]
        elements: list[DetectedElement] = []
        face_count = 0
        person_detected = False

        if raw_bytes:
            if precomputed_faces is not None:
                face_count, elements = precomputed_faces
            else:
                face_count, elements = run_apple_vision_faces(raw_bytes)
            try:
                from PIL import Image, ImageStat

                img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                width, height = img.size
                thumb = img.copy()
                thumb.thumbnail((160, 120))
                stat = ImageStat.Stat(thumb)
                r, g, b = stat.mean[:3]
                luminance = 0.299 * r + 0.587 * g + 0.114 * b

                if luminance < 45:
                    light_desc = "dim, low ambient lighting"
                elif luminance < 125:
                    light_desc = "soft, warm indoor lighting"
                elif luminance < 185:
                    light_desc = "clear, natural daylight"
                else:
                    light_desc = "bright, high-key illumination"

                if r > b + 15:
                    color_tone = "warm golden hues"
                elif b > r + 15:
                    color_tone = "cool display reflections"
                else:
                    color_tone = "balanced neutral tones"

                if face_count > 0:
                    person_detected = True
                else:
                    ycbcr = thumb.convert("YCbCr")
                    samples = list(
                        ycbcr.get_flattened_data() if hasattr(ycbcr, "get_flattened_data") else ycbcr.getdata()
                    )
                    skin_count = sum(1 for _, cb, cr in samples if 77 <= cb <= 127 and 133 <= cr <= 173)
                    person_detected = (skin_count / max(1, len(samples))) > 0.05

                objects = ["Camera Sensor", f"{width}x{height}"]
                if person_detected:
                    objects.extend([f"{max(1, face_count)} Face(s) Detected", "Person Present"])
                else:
                    objects.append("Room Interior")
            except Exception as err:
                log.warning("Pillow visual metrics note: %s", err)

        vlm_cam = (
            self._try_ollama_vlm(raw_bytes, "Describe the person and environment in this webcam image concisely.")
            if raw_bytes and person_detected
            else None
        )
        if vlm_cam:
            summary = vlm_cam
            mood = "Observed live via vision model."
        elif person_detected:
            summary = (
                f"I see you in frame ({width}x{height}) under {light_desc} with {color_tone}. "
                f"Detected {max(1, face_count)} face/presence signature."
            )
            mood = "Present and attentive."
        elif raw_bytes:
            summary = f"Camera active ({width}x{height}) in {light_desc} with {color_tone}. No person currently in frame."
            mood = "Quiet empty room."
        else:
            summary = "Camera standby — room feed idle until a live camera frame triggers."
            mood = "Camera standby."

        elapsed = (time.perf_counter() - t0) * 1000.0
        scene = VisualScene(
            source="camera",
            summary=summary,
            detected_text=[f"{width}x{height}", light_desc],
            objects=objects,
            elements=elements,
            mood_observation=mood,
            latency_ms=round(elapsed, 2),
        )
        self.last_camera_scene = scene
        return scene

    def format_vision_context_for_brain(self) -> str:
        """Format latest visual perceptions into natural system note."""
        notes = []
        if self.last_screen_scene and (time.time() - self.last_screen_scene.timestamp < 120):
            notes.append(f"[Screen vision: {self.last_screen_scene.summary}]")
        if self.last_camera_scene and (time.time() - self.last_camera_scene.timestamp < 120):
            notes.append(f"[Camera vision: {self.last_camera_scene.summary}]")
        return " ".join(notes)
