"""Ultra-natural neural text-to-speech engine for OS1.

Features:
- Primary: State-of-the-art conversational neural speech (Microsoft Edge Neural:
  en-US-GuyNeural / en-US-BrianNeural for male operator; en-US-AvaNeural / en-US-JennyNeural for Mave).
- Natural conversational pacing, breath pauses, and pronunciation normalization (e.g. 'OS1' -> 'OS 1').
- Tier-1 Memory and disk persistent cache in ~/.os1/cache/tts/ for instant sub-millisecond playback.
- Prewarming of all onboarding operator phrases for 0ms lag during setup.
- Tier-2 Local offline fallback via tuned Piper neural models (en_US-ryan-medium / en_US-amy-medium
  with natural length_scale=1.18).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import logging
import os
import re
import threading
import time
import wave
import weakref
from pathlib import Path
from typing import Any

log = logging.getLogger("os1.neural_tts")

DEFAULT_MALE_VOICE = os.environ.get("OS1_MALE_VOICE", "en-US-AndrewMultilingualNeural")
DEFAULT_FEMALE_VOICE = os.environ.get("OS1_FEMALE_VOICE", "en-US-AvaMultilingualNeural")

VOICE_KEY_TO_EDGE: dict[str, tuple[str, str]] = {
    "voice_1_warm": ("en-US-AvaMultilingualNeural", "female"),
    "voice_2_bright": ("en-US-EmmaMultilingualNeural", "female"),
    "voice_male": ("en-US-AndrewMultilingualNeural", "male"),
    "operator_male": ("en-US-AndrewMultilingualNeural", "male"),
    "operator_female": ("en-US-AvaMultilingualNeural", "female"),
}

VOICE_KEY_DEFAULT_SPEED: dict[str, float] = {
    "voice_1_warm": 0.96,
    "voice_2_bright": 1.05,
    "voice_male": 0.97,
    "operator_male": 0.93,
    "operator_female": 0.95,
}

# Calm, warm conversational pacing & natural pitch per persona
DEFAULT_MALE_RATE = "-5%"
DEFAULT_FEMALE_RATE = "-3%"
DEFAULT_OPERATOR_RATE = "-7%"
DEFAULT_MALE_PITCH = "-2Hz"
DEFAULT_FEMALE_PITCH = "+0Hz"

EDGE_TIMEOUT_SECONDS = 1.4
EDGE_COOLDOWN_SECONDS = 300.0

CACHE_DIR = Path.home() / ".os1" / "cache" / "tts"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# In-memory LRU audio cache: cache_key -> (bytes, mime_type, engine)
_MEMORY_CACHE: OrderedDict[str, tuple[bytes, str, str]] = OrderedDict()
_MAX_MEMORY_CACHE = 160
_SHARED_PIPER_VOICES: dict[str, Any] = {}
_PIPER_LOAD_LOCK = threading.Lock()
_LIVE_TTS_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mave_tts_live")
_PREWARM_TTS_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mave_tts_warm")


def load_tuned_piper_voice(model_path: Path) -> Any:
    """Load and share a Piper ONNX voice tuned for Apple Silicon/CPU (2 intra-op threads = ~4x faster)."""
    key = str(model_path)
    if key in _SHARED_PIPER_VOICES:
        return _SHARED_PIPER_VOICES[key]
    with _PIPER_LOAD_LOCK:
        if key in _SHARED_PIPER_VOICES:
            return _SHARED_PIPER_VOICES[key]
        from piper import PiperVoice

        try:
            import json
            import onnxruntime as ort
            from piper import PiperConfig

            cfg_path = Path(f"{model_path}.json")
            if cfg_path.exists():
                cfg = PiperConfig.from_dict(json.loads(cfg_path.read_text(encoding="utf-8")))
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                opts.log_severity_level = 3
                sess = ort.InferenceSession(
                    str(model_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                voice = PiperVoice(session=sess, config=cfg)
                _SHARED_PIPER_VOICES[key] = voice
                return voice
        except Exception as err:
            log.debug("Tuned ORT Piper load note, falling back to PiperVoice.load: %s", err)

        voice = PiperVoice.load(str(model_path))
        _SHARED_PIPER_VOICES[key] = voice
        return voice


def normalize_speech_text(text: str) -> str:
    """Prepare dialogue for human-grade phonetic cadence."""
    # Strip acting and stage tags: <laughter>, [softly], etc.
    cleaned = re.sub(r"<[^>]+>", "", text)
    cleaned = re.sub(r"\[[^\]]+\]", "", cleaned)

    # Convert technical acronyms into natural conversational speech
    cleaned = re.sub(r"\bMAVE(?:\s*1\.0)?\b", "Mave", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bOS1\b", "OS 1", cleaned)
    cleaned = re.sub(r"\bOS-1\b", "OS 1", cleaned)
    cleaned = re.sub(r"\bOS 1\b", "O S 1", cleaned)

    # Normalize excessive whitespace
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def split_speech_chunks(text: str, first_chunk_max_chars: int = 85, chunk_max_chars: int = 160) -> list[str]:
    """Split multi-sentence speech into crisp sequential chunks so the first sentence plays fast.

    Mirrors client-side `splitSpeechChunks` so prewarmed cache keys match streamed chunks 1:1.
    """
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return []
    if len(clean) <= first_chunk_max_chars:
        return [clean]

    raw_sentences = re.findall(r"[^.!?]+[.!?]+(?:\s+|$)|[^.!?]+$", clean)
    sentences = [s.strip() for s in raw_sentences if s.strip()]
    if len(sentences) <= 1:
        return [clean]

    chunks: list[str] = []
    # Keep Chunk 0 short (usually 1 sentence, or two very tiny ones) for lowest Time-To-First-Audio
    current = sentences[0]
    idx = 1
    while idx < len(sentences) and len(current) < 28 and (len(current) + 1 + len(sentences[idx])) <= first_chunk_max_chars:
        current = f"{current} {sentences[idx]}"
        idx += 1
    chunks.append(current)

    rest = ""
    for s in sentences[idx:]:
        if not rest:
            rest = s
        elif (len(rest) + 1 + len(s)) <= chunk_max_chars:
            rest = f"{rest} {s}"
        else:
            chunks.append(rest)
            rest = s
    if rest:
        chunks.append(rest)
    return chunks or [clean]


def _get_cache_key(text: str, voice: str, rate: str, pitch: str = "+0Hz") -> str:
    h = hashlib.sha256(f"{voice}|{rate}|{pitch}|{text}".encode("utf-8")).hexdigest()
    return h


def _cache_put(cache_key: str, val: tuple[bytes, str, str]) -> None:
    if cache_key in _MEMORY_CACHE:
        _MEMORY_CACHE.move_to_end(cache_key)
    _MEMORY_CACHE[cache_key] = val
    while len(_MEMORY_CACHE) > _MAX_MEMORY_CACHE:
        _MEMORY_CACHE.popitem(last=False)


class NeuralTtsEngine:
    """High-fidelity neural TTS with instant multi-tier caching and local fallback."""

    def __init__(self) -> None:
        self.models_dir = Path.home() / ".os1" / "models" / "piper"
        self._piper_cache: dict[str, Any] = {}
        self._inflight: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Task[tuple[bytes | None, str, str]]]] = {}
        self._edge_cooldown_until: float = 0.0
        self._edge_consecutive_failures: int = 0
        self._edge_sems: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()

    def _get_edge_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = self._edge_sems.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(2)
            self._edge_sems[loop] = sem
        return sem

    def _resolve_piper_path(self, voice_gender: str) -> Path | None:
        model_name = "en_US-amy-medium.onnx" if voice_gender.lower() == "female" else "en_US-ryan-medium.onnx"
        for base in (self.models_dir, Path.home() / ".os1" / "models" / "piper", Path.home() / ".mave" / "models" / "piper"):
            p = base / model_name
            if p.exists() and p.stat().st_size > 1_000_000:
                return p
        return None

    def prewarm_piper_models(self) -> int:
        """Load local Piper ONNX models into RAM off the event loop for fast fallback."""
        loaded = 0
        for gender in ("female", "male"):
            model_name = "en_US-amy-medium.onnx" if gender == "female" else "en_US-ryan-medium.onnx"
            if model_name in self._piper_cache:
                loaded += 1
                continue
            path = self._resolve_piper_path(gender)
            if path:
                try:
                    self._piper_cache[model_name] = load_tuned_piper_voice(path)
                    loaded += 1
                except Exception as err:
                    log.debug("Piper prewarm skipped for %s: %s", model_name, err)
        return loaded

    async def synthesize(
        self,
        text: str,
        voice_gender: str = "male",
        voice_name: str | None = None,
        rate: str | None = None,
        voice_key: str | None = None,
        speed: float | None = None,
        is_prewarm: bool = False,
    ) -> tuple[bytes | None, str, str]:
        """Synthesize dialogue into high-fidelity neural audio with single-flight deduplication.

        Returns:
            (audio_bytes, mime_type, engine_name)
        """
        clean_text = normalize_speech_text(text)
        if not clean_text:
            return None, "audio/wav", "none"

        resolved_gender = voice_gender.lower()
        preset_voice: str | None = None
        if voice_key and voice_key in VOICE_KEY_TO_EDGE:
            preset_voice, preset_gender = VOICE_KEY_TO_EDGE[voice_key]
            resolved_gender = preset_gender

        is_male = resolved_gender == "male"
        target_voice = voice_name or preset_voice or (DEFAULT_MALE_VOICE if is_male else DEFAULT_FEMALE_VOICE)
        resolved_speed = speed if speed is not None else (VOICE_KEY_DEFAULT_SPEED.get(voice_key or "", 0.97 if is_male else 0.96))
        if rate:
            target_rate = rate
        elif speed is not None or (voice_key and voice_key in VOICE_KEY_DEFAULT_SPEED):
            pct = max(-30, min(35, round((float(resolved_speed) - 1.0) * 100)))
            target_rate = f"{pct:+d}%"
        elif voice_key == "operator_male":
            target_rate = DEFAULT_OPERATOR_RATE
        else:
            target_rate = DEFAULT_MALE_RATE if is_male else DEFAULT_FEMALE_RATE

        target_pitch = DEFAULT_MALE_PITCH if is_male else DEFAULT_FEMALE_PITCH
        cache_key = _get_cache_key(clean_text, target_voice, target_rate, target_pitch)

        # 1. Check in-memory LRU cache (<0.1ms)
        if cache_key in _MEMORY_CACHE:
            _MEMORY_CACHE.move_to_end(cache_key)
            cached_bytes, cached_mime, cached_engine = _MEMORY_CACHE[cache_key]
            return cached_bytes, cached_mime, cached_engine

        # 2. Check Edge neural or tuned Piper disk cache (<2ms) before hitting network
        disk_path = CACHE_DIR / f"{cache_key}.mp3"
        if disk_path.exists():
            try:
                data = disk_path.read_bytes()
                if len(data) > 100:
                    _cache_put(cache_key, (data, "audio/mp3", "neural_edge_cached"))
                    return data, "audio/mp3", "neural_edge_cached"
            except Exception as e:
                log.debug("Disk cache read note: %s", e)

        disk_wav = CACHE_DIR / f"{cache_key}.wav"
        if disk_wav.exists():
            try:
                data = disk_wav.read_bytes()
                if len(data) > 100:
                    _cache_put(cache_key, (data, "audio/wav", "piper_neural_tuned"))
                    return data, "audio/wav", "piper_neural_tuned"
            except Exception as e:
                log.debug("Disk wav cache read note: %s", e)

        # 3. Single-flight deduplication per (loop, cache_key) so parallel prewarm + playback share one synthesis
        loop = asyncio.get_running_loop()
        existing = self._inflight.get(cache_key)
        if existing is not None:
            ex_loop, ex_task = existing
            if ex_loop is loop and not ex_task.done():
                return await asyncio.shield(ex_task)

        async def _run_synthesis() -> tuple[bytes | None, str, str]:
            # Try Edge-TTS Neural Voice when circuit breaker is closed and not disabled
            edge_disabled = os.environ.get("OS1_DISABLE_EDGE_TTS") == "1"
            now_mono = time.monotonic()
            has_local_piper = self._resolve_piper_path(resolved_gender) is not None
            piper_speculative_task: asyncio.Task[bytes | None] | None = None

            if not edge_disabled and now_mono >= self._edge_cooldown_until:
                try:
                    import edge_tts

                    async def _fetch_edge() -> bytes:
                        async with self._get_edge_semaphore():
                            comm = edge_tts.Communicate(
                                clean_text,
                                target_voice,
                                rate=target_rate,
                                pitch=target_pitch,
                            )
                            audio_buf = io.BytesIO()
                            async for chunk in comm.stream():
                                if chunk["type"] == "audio":
                                    audio_buf.write(chunk["data"])
                            return audio_buf.getvalue()

                    # Race local Piper alongside Edge on live requests (not background prewarm)
                    if has_local_piper and not is_prewarm:
                        piper_speculative_task = loop.run_in_executor(
                            _LIVE_TTS_EXECUTOR,
                            self._synthesize_piper,
                            clean_text,
                            resolved_gender,
                            resolved_speed,
                        )

                    audio_bytes = b""
                    last_err: Exception | None = None
                    max_attempts = 1 if has_local_piper else 2
                    for attempt in range(max_attempts):
                        edge_task = loop.create_task(_fetch_edge())
                        try:
                            # Do not block waiting for slow aiohttp TLS teardown when deadline expires
                            done, _ = await asyncio.wait({edge_task}, timeout=EDGE_TIMEOUT_SECONDS)
                            if edge_task in done:
                                audio_bytes = edge_task.result()
                                if len(audio_bytes) > 200:
                                    break
                            else:
                                edge_task.cancel()
                                edge_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
                                raise TimeoutError(f"Edge TTS exceeded {EDGE_TIMEOUT_SECONDS}s")
                        except Exception as err:
                            last_err = err
                            err_str = str(err).lower()
                            if "403" in err_str or "429" in err_str or "handshake" in err_str or isinstance(err, TimeoutError):
                                break
                            if attempt == 0 and max_attempts > 1:
                                await asyncio.sleep(0.15)
                    if len(audio_bytes) > 200:
                        self._edge_consecutive_failures = 0
                        if piper_speculative_task is not None and not piper_speculative_task.done():
                            piper_speculative_task.cancel()
                        try:
                            CACHE_DIR.mkdir(parents=True, exist_ok=True)
                            disk_path.write_bytes(audio_bytes)
                        except Exception as cache_err:
                            log.warning("TTS mp3 cache write failed: %s", cache_err)
                        _cache_put(cache_key, (audio_bytes, "audio/mp3", "neural_edge"))
                        return audio_bytes, "audio/mp3", "neural_edge"
                    if last_err:
                        raise last_err
                except Exception as err:
                    self._edge_consecutive_failures += 1
                    err_str = str(err).lower()
                    if (
                        "403" in err_str
                        or "429" in err_str
                        or "handshake" in err_str
                        or isinstance(err, TimeoutError)
                        or self._edge_consecutive_failures >= 2
                    ):
                        self._edge_cooldown_until = time.monotonic() + EDGE_COOLDOWN_SECONDS
                    log.warning("Edge neural TTS unavailable or timed out (%s), using tuned local Piper.", err)

            # 4. Offline/fallback: return pre-raced or dedicated-executor Piper synthesis
            if piper_speculative_task is not None:
                try:
                    piper_wav = await piper_speculative_task
                except Exception:
                    piper_wav = None
            else:
                exec_pool = _PREWARM_TTS_EXECUTOR if is_prewarm else _LIVE_TTS_EXECUTOR
                piper_wav = await loop.run_in_executor(
                    exec_pool,
                    self._synthesize_piper,
                    clean_text,
                    resolved_gender,
                    resolved_speed,
                )
            if piper_wav:
                try:
                    CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    disk_wav.write_bytes(piper_wav)
                except Exception as cache_err:
                    log.warning("TTS wav cache write failed: %s", cache_err)
                _cache_put(cache_key, (piper_wav, "audio/wav", "piper_neural_tuned"))
                return piper_wav, "audio/wav", "piper_neural_tuned"

            return None, "audio/wav", "failed"

        task = loop.create_task(_run_synthesis())
        self._inflight[cache_key] = (loop, task)
        try:
            return await asyncio.shield(task)
        finally:
            cur = self._inflight.get(cache_key)
            if cur is not None and cur[1] is task:
                self._inflight.pop(cache_key, None)

    def _synthesize_piper(
        self,
        text: str,
        voice_gender: str = "male",
        speed: float | None = None,
    ) -> bytes | None:
        """Tuned local Piper on-device synthesis with natural conversational pacing."""
        model_name = "en_US-amy-medium.onnx" if voice_gender.lower() == "female" else "en_US-ryan-medium.onnx"
        model_path = self._resolve_piper_path(voice_gender)
        if not model_path:
            return None

        try:
            if model_name not in self._piper_cache:
                log.info("Loading in-memory Piper neural voice: %s", model_name)
                self._piper_cache[model_name] = load_tuned_piper_voice(model_path)

            voice = self._piper_cache[model_name]
            from piper.config import SynthesisConfig

            clamped_speed = max(0.70, min(1.35, float(speed) if speed is not None else 1.0))
            # Softened noise_scale and noise_w_scale reduce metallic tremor on local fallback
            cfg = SynthesisConfig(
                length_scale=1.08 / clamped_speed,
                noise_scale=0.45,
                noise_w_scale=0.65,
            )

            wav_io = io.BytesIO()
            with wave.open(wav_io, "wb") as wf:
                voice.synthesize_wav(text, wf, syn_config=cfg)

            raw = wav_io.getvalue()
            if len(raw) > 100:
                return raw
        except Exception as err:
            log.warning("Piper local synthesis fallback error: %s", err)

        return None

    async def _warm_phrase_and_chunks(
        self,
        text: str,
        voice_gender: str,
        voice_key: str,
        speed: float,
    ) -> int:
        """Synthesize both the chunks used by streaming playback and full short lines."""
        normalized = normalize_speech_text(text)
        chunks = split_speech_chunks(normalized) if normalized else []
        targets = chunks if len(chunks) > 1 else [text]
        warmed = 0
        for item in targets:
            try:
                audio, _, engine = await self.synthesize(
                    item,
                    voice_gender=voice_gender,
                    voice_key=voice_key,
                    speed=speed,
                    is_prewarm=True,
                )
                if audio:
                    warmed += 1
                    if engine == "neural_edge":
                        await asyncio.sleep(0.05)
            except Exception as e:
                log.debug("Prewarm note: %s", e)
        return warmed

    async def prewarm_mave_awakening(
        self,
        voice_gender: str = "female",
        voice_key: str | None = None,
        speed: float | None = None,
    ) -> int:
        """Prewarm MAVE's awakening and active intro lines immediately after Q2 voice choice."""
        gender = "male" if str(voice_gender).lower() == "male" else "female"
        vkey = voice_key or ("voice_male" if gender == "male" else "voice_1_warm")
        spd = float(speed) if speed is not None else (0.97 if gender == "male" else 0.96)
        welcome = (
            "I'm MAVE. It's great to meet you. I'm connected to your computer, files, and routines. What should we look at together?"
            if gender == "male"
            else "I'm MAVE. It's so lovely to meet you. I'm connected to your computer, files, and routines. What should we look at together?"
        )
        targets = [
            ("Hello, I'm here.", gender, vkey, spd),
            (welcome, gender, vkey, spd),
            ("MAVE is who I am. Shall we continue?", gender, vkey, spd),
        ]
        results = await asyncio.gather(
            *(self._warm_phrase_and_chunks(t, g, k, s) for t, g, k, s in targets),
            return_exceptions=True,
        )
        return sum(r for r in results if isinstance(r, int))

    async def prewarm_onboarding_phrases(self, user_name: str = "Shivam") -> int:
        """Pre-synthesize standard onboarding script lines concurrently in priority order."""
        name = (user_name or "").strip() or "Shivam"
        loop = asyncio.get_running_loop()
        piper_task = loop.run_in_executor(_PREWARM_TTS_EXECUTOR, self.prewarm_piper_models)

        # Priority 1: immediately needed during Boot -> Setup 1/5 & Q1
        priority_phrases: list[tuple[str, str, str, float]] = [
            (
                f"Hello, {name}. You're about to meet MAVE. A few quick questions first, and then it's all yours.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "First one, so I can match your natural social energy. When you have a free evening, are you out with people, or happier on your own?",
                "male",
                "operator_male",
                0.93,
            ),
            ("Hello, I'm here.", "female", "voice_1_warm", 0.96),
            ("Hello, I'm here.", "male", "voice_male", 0.97),
            (
                "I'm MAVE. It's so lovely to meet you. I'm connected to your computer, files, and routines. What should we look at together?",
                "female",
                "voice_1_warm",
                0.96,
            ),
            (
                "I'm MAVE. It's great to meet you. I'm connected to your computer, files, and routines. What should we look at together?",
                "male",
                "voice_male",
                0.97,
            ),
        ]

        # Priority 2: Setup Q2, Q3, clarifications & handoff
        secondary_phrases: list[tuple[str, str, str, float]] = [
            (
                "Hello, there. You're about to meet MAVE. A few quick questions first, and then it's all yours.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                f"Hello, {name}. Whenever you're ready to meet your MAVE, tap 'Let's begin' or say 'Let's begin'.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "MAVE is an intuitive artificial intelligence designed to listen, learn, and grow with you. I'll ask three quick calibration questions to tune voice and personality. Whenever you're ready, say 'Let's begin' or tap the button.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "You paused there. Not sure? Take your time — I'm just calibrating whether MAVE should bring brisk energy or a quieter pace.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "Just asking how you like to spend your free evenings — out with people, or happier on your own? It tunes MAVE's pacing and conversational energy.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "Understood — you value quiet time on your own, so I'll keep things calm and unhurried. Next. Which voice and persona feels right for yours: female or male?",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "Understood — you recharge around people, so I'll keep things expressive and upbeat. Next. Which voice and persona feels right for yours: female or male?",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "Understood — a bit of both, so I'll adapt naturally to your mood. Next. Which voice and persona feels right for yours: female or male?",
                "male",
                "operator_male",
                0.93,
            ),
            ("Female, male, or I can choose for you.", "male", "operator_male", 0.93),
            (
                "Setting a warm female voice and feminine companion persona. And the last one, so MAVE understands how you connect emotionally: tell me a little about you and your mom.",
                "male",
                "operator_male",
                0.93,
            ),
            (
                "Setting a grounded male voice and masculine companion persona. And the last one, so MAVE understands how you connect emotionally: tell me a little about you and your mom.",
                "male",
                "operator_male",
                0.93,
            ),
            ("Tell me a little about how things are between you two.", "male", "operator_male", 0.93),
            (
                "That's plenty. Thank you. Your voice and personality settings are ready — one moment. MAVE is waking up.",
                "male",
                "operator_male",
                0.93,
            ),
        ]

        # Warm priority items cleanly in order without saturating CPU threadpool
        count = 0
        await piper_task
        for t, g, k, s in (*priority_phrases, *secondary_phrases):
            try:
                count += await self._warm_phrase_and_chunks(t, g, k, s)
            except Exception as e:
                log.debug("Prewarm item note: %s", e)
        log.info("Pre-warmed %d neural voice chunks/phrases.", count)
        return count


# Singleton instance
neural_tts = NeuralTtsEngine()
