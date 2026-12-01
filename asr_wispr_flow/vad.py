import os
from typing import Optional, List
import numpy as np
import onnxruntime
import faster_whisper

class SileroVADStream:
    """
    Production-Grade Dual-Gated Silero VAD v6:
    1. Adaptive RMS Energy Floor (default 0.004): Captures soft/quiet speakers while filtering fan hiss.
    2. ONNX Silero VAD (0.52 threshold / 0.30 neg_threshold): High-confidence human speech detection.
    3. Natural Clause Timing (850ms silence): Prevents cutting off speech mid-sentence.
    4. Extended Max Duration (30s): Enables full flowing paragraphs without artificial 4s chopping.
    """
    def __init__(
        self,
        threshold: float = 0.52,
        neg_threshold: float = 0.30,
        min_speech_duration_ms: int = 192,
        min_silence_duration_ms: int = 850,
        max_speech_duration_ms: int = 30000,
        pre_speech_buffer_ms: int = 300,
        min_rms_threshold: float = 0.004,
        sample_rate: int = 16000
    ):
        self.sample_rate = sample_rate
        self.threshold = threshold
        self.neg_threshold = neg_threshold
        self.chunk_size = 512   # 32ms at 16kHz
        self.context_size = 64  # 4ms at 16kHz
        self.base_rms_threshold = min_rms_threshold
        self.min_rms_threshold = min_rms_threshold
        self.noise_rms_ema = min_rms_threshold
        
        self.min_speech_chunks = max(1, min_speech_duration_ms // 32)
        self.min_silence_chunks = max(1, min_silence_duration_ms // 32)
        self.max_speech_chunks = max(10, max_speech_duration_ms // 32)
        self.pre_speech_buffer_chunks = max(1, pre_speech_buffer_ms // 32)

        vad_path = os.path.join(
            os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx"
        )
        if not os.path.exists(vad_path):
            raise FileNotFoundError(f"Silero VAD ONNX model not found at {vad_path}")

        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4

        self.session = onnxruntime.InferenceSession(
            vad_path,
            providers=["CPUExecutionProvider"],
            sess_options=opts
        )

        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, self.context_size), dtype=np.float32)
        self.is_speaking = False
        self.speech_chunks_count = 0
        self.silence_chunks_count = 0
        self.total_speaking_chunks = 0
        self.pre_buffer: List[np.ndarray] = []
        self.current_chunks: List[np.ndarray] = []

    def get_current_audio(self) -> Optional[np.ndarray]:
        if self.is_speaking and self.current_chunks:
            return np.concatenate(self.current_chunks)
        return None

    def force_commit(self) -> Optional[np.ndarray]:
        if self.current_chunks and len(self.current_chunks) >= self.min_speech_chunks:
            audio = np.concatenate(self.current_chunks)
            rms = float(np.sqrt(np.mean(audio**2)))
            self.reset()
            if rms >= self.min_rms_threshold:
                return audio
        self.reset()
        return None

    def step(self, chunk: np.ndarray) -> dict:
        chunk = np.asarray(chunk, dtype=np.float32)
        if np.isnan(chunk).any() or np.isinf(chunk).any():
            chunk = np.nan_to_num(chunk, nan=0.0, posinf=0.0, neginf=0.0)
        assert chunk.ndim == 1 and len(chunk) == self.chunk_size

        # 1. Energy Gating with adaptive floor: reject hiss/fan without dropping soft spoken voices
        rms = float(np.sqrt(np.mean(chunk**2)))
        dynamic_floor = max(self.base_rms_threshold, min(0.025, self.noise_rms_ema * 1.45))
        chunk_has_energy = rms >= dynamic_floor

        chunk_2d = chunk.reshape(1, self.chunk_size)
        inp = np.concatenate([self.context, chunk_2d], axis=1)

        out, self.h, self.c = self.session.run(
            None,
            {"input": inp, "h": self.h, "c": self.c}
        )
        self.context = chunk_2d[:, -self.context_size:]
        raw_prob = float(out[0])

        # Update ambient noise floor only when Silero confirms non-speech
        if not self.is_speaking and raw_prob < self.neg_threshold and rms < 0.03:
            self.noise_rms_ema = 0.96 * self.noise_rms_ema + 0.04 * rms
            self.min_rms_threshold = max(self.base_rms_threshold, min(0.025, self.noise_rms_ema * 1.45))

        # If energy is below ambient noise floor, suppress probability to zero
        prob = raw_prob if chunk_has_energy else 0.0
        is_speech = prob >= self.threshold

        state = "SILENCE"
        finished_audio = None

        if not self.is_speaking:
            self.pre_buffer.append(chunk)
            if len(self.pre_buffer) > self.pre_speech_buffer_chunks:
                self.pre_buffer.pop(0)

            if is_speech:
                self.speech_chunks_count += 1
                if self.speech_chunks_count >= self.min_speech_chunks:
                    self.is_speaking = True
                    state = "SPEECH_START"
                    self.current_chunks = list(self.pre_buffer)
                    self.silence_chunks_count = 0
                    self.total_speaking_chunks = len(self.current_chunks)
            else:
                self.speech_chunks_count = 0
        else:
            self.current_chunks.append(chunk)
            self.total_speaking_chunks += 1
            
            hit_max_limit = self.total_speaking_chunks >= self.max_speech_chunks
            
            if prob < self.neg_threshold or hit_max_limit:
                self.silence_chunks_count += 1
                if self.silence_chunks_count >= self.min_silence_chunks or hit_max_limit:
                    self.is_speaking = False
                    state = "SPEECH_END"
                    if len(self.current_chunks) > 0:
                        candidate_audio = np.concatenate(self.current_chunks)
                        # Verify candidate audio has real speech energy
                        audio_rms = float(np.sqrt(np.mean(candidate_audio**2)))
                        if audio_rms >= self.min_rms_threshold and len(candidate_audio) >= 4800:
                            finished_audio = candidate_audio
                    
                    self.current_chunks = []
                    self.pre_buffer = []
                    self.speech_chunks_count = 0
                    self.silence_chunks_count = 0
                    self.total_speaking_chunks = 0
                    self.h = np.zeros((1, 1, 128), dtype=np.float32)
                    self.c = np.zeros((1, 1, 128), dtype=np.float32)
                else:
                    state = "SPEAKING"
            else:
                self.silence_chunks_count = 0
                state = "SPEAKING"

        return {
            "prob": round(prob, 4),
            "rms": round(rms, 4),
            "is_speech": is_speech,
            "state": state,
            "finished_audio": finished_audio
        }
