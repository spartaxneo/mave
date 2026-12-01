import os
import sys
import io
import time
import json
import base64
import asyncio
import threading
import concurrent.futures
from typing import Optional, List

import numpy as np
import scipy.io.wavfile as wavfile
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import soundfile as sf

from asr_engine import ASREngine
from formatter import WisprFormatter
from vad import SileroVADStream
from mac_typer import paste_into_active_app, get_frontmost_app

app = FastAPI(title="Wispr Flow SOTA Dictation & Translation Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

engine: Optional[ASREngine] = None
_engine_lock = threading.Lock()

drafter_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="DrafterWorker")
final_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="FinalASRWorker")


def get_engine() -> ASREngine:
    global engine
    if engine is None:
        with _engine_lock:
            if engine is None:
                engine = ASREngine()
                print("[Server] Wispr Flow Dual-Engine initialized successfully on Metal GPU.")
    return engine


def _decode_audio_to_16k_float(audio_bytes: bytes) -> np.ndarray:
    """Decode WAV/FLAC/OGG via soundfile or WebM/Opus/MP4/MP3 via PyAV into 16kHz mono float32."""
    if not audio_bytes:
        return np.zeros(0, dtype=np.float32)

    try:
        audio_data, sr = sf.read(io.BytesIO(audio_bytes))
        if audio_data.ndim > 1:
            audio_data = audio_data.mean(axis=1)
        audio_data = audio_data.astype(np.float32)
        if sr != 16000 and len(audio_data) > 0:
            new_len = max(1, int(round(len(audio_data) * 16000 / sr)))
            audio_data = np.interp(
                np.linspace(0, len(audio_data), new_len, endpoint=False),
                np.arange(len(audio_data)),
                audio_data,
            ).astype(np.float32)
        return audio_data
    except Exception:
        pass

    import av

    fmt = "webm" if audio_bytes[:4] == b"\x1a\x45\xdf\xa3" else None
    with av.open(io.BytesIO(audio_bytes), format=fmt) as container:
        if len(container.streams.audio) == 0:
            return np.zeros(0, dtype=np.float32)
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)
        chunks = []
        for frame in container.decode(stream):
            for rframe in resampler.resample(frame):
                chunks.append(rframe.to_ndarray()[0])
        return np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)


@app.on_event("startup")
async def startup_event():
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    asyncio.create_task(asyncio.to_thread(get_engine))


@app.get("/health")
async def health():
    return {"ok": True, "engine_ready": engine is not None}


@app.get("/", response_class=HTMLResponse)
async def get_index():
    index_file = os.path.join(static_dir, "index.html")
    if os.path.exists(index_file):
        with open(index_file, "r", encoding="utf-8") as f:
            return HTMLResponse(f.read())
    return HTMLResponse("<h1>Wispr Flow Backend Running</h1>")


@app.get("/api/frontmost_app")
async def api_frontmost_app():
    return {"app": get_frontmost_app()}


@app.post("/api/transcribe_file")
async def transcribe_file(
    file: UploadFile = File(...),
    task: str = Form("transcribe"),
    language: Optional[str] = Form(None),
    style: str = Form("clean"),
    custom_words: Optional[str] = Form(None),
    auto_paste: bool = Form(False)
):
    try:
        audio_bytes = await file.read()

        c_words = []
        if custom_words:
            try:
                c_words = json.loads(custom_words)
            except Exception:
                c_words = [w.strip() for w in custom_words.split(",") if w.strip()]

        def _run_sync() -> dict:
            asr = get_engine()
            audio_data = _decode_audio_to_16k_float(audio_bytes)
            return asr.transcribe(
                audio_data,
                language=language if language != "auto" else None,
                task=task,
                style=style,
                custom_words=c_words
            )

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(final_pool, _run_sync)

        if auto_paste and result.get("text"):
            result["auto_paste"] = await asyncio.to_thread(paste_into_active_app, result["text"] + " ")

        return JSONResponse(result)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.websocket("/ws/stream")
async def websocket_stream(websocket: WebSocket):
    await websocket.accept()
    
    current_threshold = 0.52
    current_min_silence = 850
    
    vad = SileroVADStream(
        threshold=current_threshold,
        neg_threshold=0.30,
        min_speech_duration_ms=192,
        min_silence_duration_ms=current_min_silence,
        max_speech_duration_ms=30000,
        pre_speech_buffer_ms=300,
        min_rms_threshold=0.004
    )
    
    current_task = "transcribe"
    current_language = None
    current_style = "clean"
    current_custom_words = []
    current_auto_paste = False
    
    pcm_stream_buffer = np.array([], dtype=np.float32)
    
    asr_queue = asyncio.Queue()
    is_busy = False
    is_drafting = False
    last_vad_state = "SILENCE"
    vad_chunk_count = 0
    audio_packet_count = 0

    # Dedicated Live Drafter Task: streams interim text with zero blocking
    async def drafter_worker():
        nonlocal is_drafting
        loop = asyncio.get_running_loop()
        last_emitted_text = ""
        while True:
            await asyncio.sleep(0.09)  # ~11 times per second
            if vad.is_speaking and not is_drafting and not is_busy and asr_queue.empty():
                curr_audio = vad.get_current_audio()
                if curr_audio is not None and len(curr_audio) >= 4800:  # At least 300ms
                    is_drafting = True
                    try:
                        t0 = time.time()
                        audio_slice = np.copy(curr_audio)
                        draft_text = await loop.run_in_executor(
                            drafter_pool,
                            lambda: get_engine().draft_live(
                                audio_slice,
                                task=current_task,
                                language=current_language
                            )
                        )
                        if draft_text and draft_text != last_emitted_text:
                            last_emitted_text = draft_text
                            lat = round((time.time() - t0) * 1000, 1)
                            await websocket.send_json({
                                "type": "interim",
                                "text": draft_text,
                                "latency_ms": lat
                            })
                    except Exception as ex:
                        print(f"[Live Drafter Error] {ex}")
                    finally:
                        is_drafting = False
            elif not vad.is_speaking:
                last_emitted_text = ""

    async def asr_worker():
        nonlocal is_busy
        loop = asyncio.get_running_loop()
        while True:
            job = await asr_queue.get()
            if job is None:
                break

            audio_data = job["audio"]
            task = job["task"]
            lang = job["language"]
            style = job["style"]
            c_words = job["custom_words"]
            auto_paste = job["auto_paste"]
            
            is_busy = True
            try:
                res = await loop.run_in_executor(
                    final_pool,
                    lambda: get_engine().transcribe(
                        audio_data,
                        language=lang,
                        task=task,
                        style=style,
                        custom_words=c_words,
                        max_tokens=128
                    )
                )
                
                text_to_send = res["text"] if style != "verbatim" else (res["text"] or res["raw_text"])
                
                # Only emit if text is real (suppresses silence and hallucinations)
                if text_to_send:
                    print(f"[ASR Worker] Final ({res['latency_ms']}ms): '{text_to_send}'")
                    paste_info = None
                    if auto_paste:
                        paste_info = await asyncio.to_thread(paste_into_active_app, text_to_send + " ")

                    wav_bytes_io = io.BytesIO()
                    int16_audio = (np.clip(audio_data, -1.0, 1.0) * 32767).astype(np.int16)
                    wavfile.write(wav_bytes_io, 16000, int16_audio)
                    b64_wav = base64.b64encode(wav_bytes_io.getvalue()).decode("ascii")

                    await websocket.send_json({
                        "type": "final",
                        "text": text_to_send,
                        "raw_text": res["raw_text"],
                        "language": res["language"],
                        "duration_sec": res["duration_sec"],
                        "latency_ms": res["latency_ms"],
                        "engine": res.get("engine", "Wispr Flow"),
                        "audio_b64": b64_wav,
                        "auto_paste": paste_info
                    })
            except Exception as ex:
                print(f"[ASR Worker Error] {ex}")
            finally:
                is_busy = False
                asr_queue.task_done()

    worker_task = asyncio.create_task(asr_worker())
    drafter_task = asyncio.create_task(drafter_worker())
    print("[WebSocket] Client connected for Wispr Flow session.")

    try:
        while True:
            try:
                message = await websocket.receive()
            except (RuntimeError, WebSocketDisconnect):
                break

            if message.get("type") == "websocket.disconnect":
                break

            if "bytes" in message and message["bytes"]:
                raw_bytes = message["bytes"]
                audio_packet_count += 1
                rem = len(raw_bytes) % 4
                if rem != 0:
                    raw_bytes = raw_bytes[:-rem]
                if raw_bytes:
                    new_samples = np.nan_to_num(
                        np.frombuffer(raw_bytes, dtype=np.float32),
                        nan=0.0,
                        posinf=0.0,
                        neginf=0.0,
                    )
                    pcm_stream_buffer = np.concatenate([pcm_stream_buffer, new_samples])
                
                # Process all complete 512-sample (32ms) frames
                while len(pcm_stream_buffer) >= 512:
                    sub_chunk = pcm_stream_buffer[:512]
                    pcm_stream_buffer = pcm_stream_buffer[512:]
                    vad_chunk_count += 1
                    
                    res = vad.step(sub_chunk)
                    prob = res["prob"]
                    state = res["state"]
                    
                    # Throttle VAD updates (10Hz or on state change)
                    if state != last_vad_state or vad_chunk_count % 4 == 0:
                        last_vad_state = state
                        await websocket.send_json({
                            "type": "vad",
                            "prob": prob,
                            "state": state
                        })
                    
                    if state == "SPEECH_START":
                        print(f"[VAD] SPEECH_START at prob={prob}")
                        await websocket.send_json({
                            "type": "speech_start",
                            "timestamp": time.time()
                        })

                    elif state == "SPEECH_END":
                        finished_audio = res["finished_audio"]
                        if finished_audio is not None and len(finished_audio) >= 4800:
                            print(f"[VAD] SPEECH_END detected ({len(finished_audio)/16000:.2f}s). Dispatching to ASR...")
                            await asr_queue.put({
                                "type": "final",
                                "audio": np.copy(finished_audio),
                                "task": current_task,
                                "language": current_language,
                                "style": current_style,
                                "custom_words": current_custom_words,
                                "auto_paste": current_auto_paste
                            })

            elif "text" in message and message["text"]:
                try:
                    data = json.loads(message["text"])
                except Exception:
                    continue
                msg_type = data.get("type")
                if msg_type == "config":
                    current_task = data.get("task", "transcribe")
                    lang_val = data.get("language")
                    current_language = None if (not lang_val or lang_val == "auto") else lang_val
                    current_style = data.get("style", "clean")
                    current_custom_words = data.get("custom_words", [])
                    current_auto_paste = bool(data.get("auto_paste", False))
                    
                    if "vad_threshold" in data:
                        current_threshold = float(data["vad_threshold"])
                        vad.threshold = current_threshold
                        vad.neg_threshold = max(0.22, current_threshold - 0.22)
                    if "min_silence_ms" in data:
                        current_min_silence = max(500, int(data["min_silence_ms"]))
                        vad.min_silence_chunks = max(15, current_min_silence // 32)
                        
                    print(f"[WebSocket] Config: task={current_task}, lang={current_language}, style={current_style}, auto_paste={current_auto_paste}, custom_words={len(current_custom_words)}")
                    await websocket.send_json({
                        "type": "config_ack",
                        "task": current_task,
                        "language": current_language or "auto",
                        "style": current_style,
                        "auto_paste": current_auto_paste
                    })
                elif msg_type == "stop":
                    forced_audio = vad.force_commit()
                    if forced_audio is not None and len(forced_audio) >= 4800:
                        print(f"[WebSocket] Stop requested, committing pending audio: {len(forced_audio)/16000:.2f}s")
                        await asr_queue.put({
                            "type": "final",
                            "audio": forced_audio,
                            "task": current_task,
                            "language": current_language,
                            "style": current_style,
                            "custom_words": current_custom_words,
                            "auto_paste": current_auto_paste
                        })

    except (WebSocketDisconnect, Exception) as e:
        print(f"[WebSocket] Session closed ({e})")
    finally:
        drafter_task.cancel()
        await asr_queue.put(None)
        await worker_task
