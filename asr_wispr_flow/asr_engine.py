import os
import threading
import time
from typing import List, Optional, Set
import numpy as np
import mlx.core as mx
import mlx_whisper.load_models as lm
import mlx_whisper.audio as whisper_audio
from mlx_whisper.decoding import DecodingOptions
import fermion
import soundfile as sf
from formatter import WisprFormatter

DRAFTER_MODEL_NAME = "mlx-community/whisper-tiny"
MIN_RMS_ENERGY = 0.0025

# Known phantom hallucinations emitted by ASR models on ambient room noise
HALLUCINATIONS: Set[str] = {
    "mm no yes,", "mm, but how about.", "we just.",
    "and it's already.", "okay,.", "behind showed.", "thanks for watching.",
    "thank you for watching.", "subtitles by", "please subscribe", "like and subscribe",
}
SOFT_FILLER_HALLUCINATIONS: Set[str] = {"mm", "ah", "huh"}

class ASREngine:
    """
    Wispr Flow Dual-SOTA Architecture:
    1. Ultra-Fast English Dictation: Phonon-2 (FastConformer-TDT on Apple Silicon MLX GPU)
       - ~164 MB RAM, ~60-80ms latency, zero repetition loops, hotword regex
    2. Multilingual Dictation & Neural Translation: Whisper on Apple Silicon Metal GPU (~75-120ms)
       - Hindi (हिन्दी / Hinglish), French, Spanish, German, Japanese, and 99+ languages
       - Transcribes natively in Hindi/foreign language or translates live to English
    3. Noise & Hallucination Suppression:
       - Low-energy audio is rejected before decoding to eliminate writing during silence
    """
    def __init__(self):
        print(f"[ASREngine] Initializing Wispr Flow Multi-Engine on Apple Silicon MLX GPU...")
        t0 = time.time()
        self._mlx_lock = threading.Lock()
        
        # 1. Phonon-2 (Primary English Dictation Engine)
        print("[ASREngine] Loading Phonon-2 (Fermion / Parakeet TDT)...")
        self.phonon = fermion.load_speech("phonon-2")
        print(f"[ASREngine] Phonon-2 loaded successfully.")

        # 2. Whisper (Multilingual Transcription & Neural Translation Engine)
        print(f"[ASREngine] Loading Whisper Multilingual Engine ({DRAFTER_MODEL_NAME})...")
        self.whisper = lm.load_model(DRAFTER_MODEL_NAME, dtype=mx.float16)
        print(f"[ASREngine] Both engines loaded in {time.time() - t0:.2f}s.")

        # Pre-compile Metal shaders with real audio samples
        print("[ASREngine] Pre-compiling Metal shaders with real audio samples...")
        script_dir = os.path.dirname(os.path.abspath(__file__))
        test_wav = os.path.join(script_dir, "test_speech.wav")
        french_wav = os.path.join(script_dir, "french_test.wav")

        if os.path.exists(test_wav):
            warm_audio, sr = sf.read(test_wav)
            warm_slice = warm_audio[:min(len(warm_audio), int(1.5 * sr))].astype(np.float32)
            self.phonon.transcribe_array(warm_slice)
            
            mel = whisper_audio.log_mel_spectrogram(warm_slice, n_mels=self.whisper.dims.n_mels, padding=whisper_audio.N_SAMPLES)
            seg = whisper_audio.pad_or_trim(mel, whisper_audio.N_FRAMES, axis=-2).astype(mx.float16)
            self.whisper.decode(seg, DecodingOptions(task="transcribe", fp16=True, without_timestamps=True, sample_len=16))
        
        if os.path.exists(french_wav):
            warm_fr, sr = sf.read(french_wav)
            warm_slice_fr = warm_fr[:min(len(warm_fr), int(1.5 * sr))].astype(np.float32)
            mel_fr = whisper_audio.log_mel_spectrogram(warm_slice_fr, n_mels=self.whisper.dims.n_mels, padding=whisper_audio.N_SAMPLES)
            seg_fr = whisper_audio.pad_or_trim(mel_fr, whisper_audio.N_FRAMES, axis=-2).astype(mx.float16)
            self.whisper.decode(seg_fr, DecodingOptions(task="translate", fp16=True, without_timestamps=True, sample_len=16))

        print("[ASREngine] All Metal shaders fully compiled and warmed up. Ready for instant dictation & translation.")

    def draft_live(
        self,
        audio_np: np.ndarray,
        task: str = "transcribe",
        language: Optional[str] = None
    ) -> str:
        """
        Ultra-fast live interim streaming (~60-90ms latency).
        - Noise gate: rejects silence/breathing before GPU execution
        - If task == 'translate': streams English translation via Whisper
        - If task == 'transcribe' and language is Hindi or other non-English: streams native transcription via Whisper
        - If task == 'transcribe' and language is English/Auto: streams via Phonon-2 (sub-80ms)
        """
        if len(audio_np) < 3200:  # < 200ms
            return ""

        if audio_np.ndim > 1:
            audio_np = audio_np.mean(axis=1)
        audio_np = audio_np.astype(np.float32)

        # RMS Energy check: reject dead silence while preserving quiet MacBook mic speech
        rms = float(np.sqrt(np.mean(audio_np**2)))
        if rms < MIN_RMS_ENERGY:
            return ""

        try:
            is_translation = (task == "translate")
            is_non_english = bool(language and language not in ["auto", "en"])

            if is_translation or is_non_english:
                # Use Multilingual Whisper on Metal GPU (serialized for MLX Metal thread safety)
                with self._mlx_lock:
                    mel = whisper_audio.log_mel_spectrogram(
                        audio_np, n_mels=self.whisper.dims.n_mels, padding=whisper_audio.N_SAMPLES
                    )
                    segment = whisper_audio.pad_or_trim(mel, whisper_audio.N_FRAMES, axis=-2).astype(mx.float16)

                    lang = language if (language and language != "auto") else None
                    sub_task = "translate" if is_translation else "transcribe"

                    opts = DecodingOptions(
                        task=sub_task,
                        language=lang,
                        temperature=0.0,
                        fp16=True,
                        without_timestamps=True,
                        sample_len=32
                    )
                    res = self.whisper.decode(segment, opts)
                text = res.text.strip()

                low = text.lower()
                if low in HALLUCINATIONS or (low in SOFT_FILLER_HALLUCINATIONS and rms < 0.006):
                    return ""
                if len(text.split()) > 4 and len(set(text.split())) <= 2:
                    return ""
                return text
            else:
                # English dictation via Phonon-2 (sub-80ms decode, serialized on Metal lock)
                with self._mlx_lock:
                    res = self.phonon.transcribe_array(audio_np)
                text = res[0].strip() if res and len(res) > 0 else ""
                low = text.lower()
                if low in HALLUCINATIONS or (low in SOFT_FILLER_HALLUCINATIONS and rms < 0.006):
                    return ""
                return text
        except Exception as e:
            print(f"[ASREngine Draft Error] {e}")
            return ""

    def transcribe(
        self,
        audio_np: np.ndarray,
        language: Optional[str] = None,
        task: str = "transcribe",
        temperature: float = 0.0,
        style: str = "clean",
        custom_words: Optional[List[str]] = None,
        max_tokens: int = 128
    ) -> dict:
        """
        High-precision SOTA final transcription and formatting.
        - Suppresses noise hallucinations without dropping valid short answers ("yes", "sure")
        - Multilingual support for Hindi and 99+ languages
        """
        t0 = time.time()
        if audio_np.ndim > 1:
            audio_np = audio_np.mean(axis=1)
        audio_np = audio_np.astype(np.float32)

        duration_sec = len(audio_np) / 16000.0

        if len(audio_np) < 3200:
            return {
                "text": "",
                "raw_text": "",
                "language": language or "en",
                "latency_ms": 0.0,
                "duration_sec": duration_sec
            }

        # Energy gate: reject pure silence chunks while keeping soft spoken words
        rms = float(np.sqrt(np.mean(audio_np**2)))
        if rms < MIN_RMS_ENERGY:
            return {
                "text": "",
                "raw_text": "",
                "language": language or "en",
                "latency_ms": 0.0,
                "duration_sec": duration_sec
            }

        valid_words = [w.strip() for w in custom_words if w.strip()] if custom_words else []
        is_translation = (task == "translate")
        is_non_english = bool(language and language not in ["auto", "en"])

        if is_translation or is_non_english:
            with self._mlx_lock:
                mel = whisper_audio.log_mel_spectrogram(
                    audio_np, n_mels=self.whisper.dims.n_mels, padding=whisper_audio.N_SAMPLES
                )
                detected_lang = language if (language and language != "auto") else None
                segment = whisper_audio.pad_or_trim(mel, whisper_audio.N_FRAMES, axis=-2).astype(mx.float16)

                sub_task = "translate" if is_translation else "transcribe"
                options = DecodingOptions(
                    task=sub_task,
                    language=detected_lang,
                    temperature=temperature,
                    fp16=True,
                    without_timestamps=True,
                    sample_len=max_tokens
                )
                decode_result = self.whisper.decode(segment, options)
            raw_text = decode_result.text.strip()
            detected_out_lang = detected_lang or "auto"
            engine_name = "Whisper Neural Engine (Apple Metal GPU)"
        else:
            # SOTA Primary Dictation: Phonon-2 (sub-100ms MLX GPU decode)
            with self._mlx_lock:
                res = self.phonon.transcribe_array(audio_np)
            raw_text = res[0].strip() if res and len(res) > 0 else ""
            detected_out_lang = "en"
            engine_name = "Phonon-2 (MLX GPU)"

        # Check for noise hallucination
        low_raw = raw_text.lower().strip()
        if low_raw in HALLUCINATIONS or (low_raw in SOFT_FILLER_HALLUCINATIONS and rms < 0.006):
            raw_text = ""

        # Wispr Flow post-processing
        if raw_text:
            formatted_text = WisprFormatter.format_text(
                raw_text,
                style=style,
                custom_words=valid_words
            )
        else:
            formatted_text = ""

        latency_ms = (time.time() - t0) * 1000.0

        return {
            "text": formatted_text,
            "raw_text": raw_text,
            "language": detected_out_lang,
            "latency_ms": round(latency_ms, 1),
            "duration_sec": round(duration_sec, 2),
            "engine": engine_name
        }
