"""LiveKit TTS adapter backed by local CosyVoice2 / Expressive Piper (zero Fish Audio keys)."""

from __future__ import annotations

import logging
import os
import uuid
from typing import Any

import httpx
from livekit.agents import APIConnectOptions, tts

log = logging.getLogger("os1.cosyvoice2_tts")


class _CosyVoice2ChunkedStream(tts.ChunkedStream):
    def __init__(
        self,
        *,
        tts_plugin: CosyVoice2TTS,
        input_text: str,
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(tts=tts_plugin, input_text=input_text, conn_options=conn_options)
        self._plugin = tts_plugin

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        req_id = uuid.uuid4().hex[:12]
        output_emitter.initialize(
            request_id=req_id,
            sample_rate=self._plugin.sample_rate,
            num_channels=1,
            mime_type="audio/wav",
        )
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._plugin.client_token:
            headers["Authorization"] = f"Bearer {self._plugin.client_token}"

        url = f"{self._plugin.orchestrator_url}/os1/voice/synthesize"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                json={"text": self._input_text, "sample_rate": self._plugin.sample_rate},
                headers=headers,
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()

        import base64

        audio_b64 = data.get("audio_base64", "")
        if audio_b64:
            wav_bytes = base64.b64decode(audio_b64)
            output_emitter.push(wav_bytes)
        output_emitter.flush()


class CosyVoice2TTS(tts.TTS):
    """LiveKit TTS provider delegating synthesis to Mave's CosyVoice2 orchestrator stack."""

    def __init__(
        self,
        *,
        orchestrator_url: str | None = None,
        client_token: str | None = None,
        voice_key: str = "voice_1_warm",
        speed: float = 0.96,
        sample_rate: int = 24000,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=sample_rate,
            num_channels=1,
        )
        self.orchestrator_url = (orchestrator_url or os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:9000")).rstrip("/")
        self.client_token = client_token or os.environ.get("OS1_CLIENT_TOKEN", "")
        self.voice_key = voice_key
        self.speed = speed

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = APIConnectOptions(),
    ) -> tts.ChunkedStream:
        return _CosyVoice2ChunkedStream(tts_plugin=self, input_text=text, conn_options=conn_options)
