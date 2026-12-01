"""LiveKit STT adapter backed by Mave's local Faster-Whisper / MLX Whisper engine."""

from __future__ import annotations

import base64
import io
import os
import wave
from typing import Any

import httpx
from livekit.agents import APIConnectOptions, stt
from livekit.agents.types import NOT_GIVEN, NotGivenOr
from livekit.agents.utils import AudioBuffer


class LocalWhisperSTT(stt.STT):
    """On-device STT using orchestrator's Faster-Whisper / Apple Silicon MLX endpoint."""

    def __init__(
        self,
        *,
        orchestrator_url: str | None = None,
        client_token: str | None = None,
    ) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self.orchestrator_url = (orchestrator_url or os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:9000")).rstrip("/")
        self.client_token = client_token or os.environ.get("OS1_CLIENT_TOKEN", "")

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        frame = buffer if not isinstance(buffer, list) else buffer[0]
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(frame.num_channels)
            wf.setsampwidth(2)
            wf.setframerate(frame.sample_rate)
            wf.writeframes(bytes(frame.data))

        audio_b64 = base64.b64encode(wav_buf.getvalue()).decode("ascii")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.client_token:
            headers["Authorization"] = f"Bearer {self.client_token}"

        text = ""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.orchestrator_url}/os1/audio/transcribe",
                    json={"audio_base64": audio_b64, "sample_rate": frame.sample_rate},
                    headers=headers,
                )
                if resp.is_success:
                    data: dict[str, Any] = resp.json()
                    text = (data.get("text") or "").strip()
        except Exception:
            text = ""

        lang_str = language if isinstance(language, str) else "en"
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(language=lang_str, text=text)],
        )
