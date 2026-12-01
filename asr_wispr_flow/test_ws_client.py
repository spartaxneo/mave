import asyncio
import json
import time
import numpy as np
import scipy.io.wavfile as wavfile
import websockets

async def run_test(wav_path, task="transcribe", lang="auto"):
    sr, audio = wavfile.read(wav_path)
    if audio.dtype == np.int16:
        audio = audio.astype(np.float32) / 32768.0

    uri = "ws://127.0.0.1:7860/ws/stream"
    print(f"\n==========================================")
    print(f"Connecting to {uri} (Task: {task}, Lang: {lang})...")
    async with websockets.connect(uri) as ws:
        config = {
            "type": "config",
            "task": task,
            "language": lang,
            "style": "clean",
            "custom_words": ["Wispr Flow", "MLX", "PyTorch"],
            "auto_paste": False,
            "vad_threshold": 0.50,
            "min_silence_ms": 500
        }
        await ws.send(json.dumps(config))
        print("Sent config")

        finals_received = []
        interims_received = []

        async def listen():
            try:
                while True:
                    msg = await ws.recv()
                    data = json.loads(msg)
                    mtype = data.get("type")
                    if mtype == "final":
                        finals_received.append(data)
                        print(f"  [FINAL] \"{data.get('text')}\" (latency={data.get('latency_ms')}ms, duration={data.get('duration_sec')}s)")
                    elif mtype == "interim":
                        interims_received.append(data.get("text"))
                        print(f"  [LIVE INTERIM] \"{data.get('text')}\" (latency={data.get('latency_ms')}ms)")
                    elif mtype == "speech_start":
                        print("  [VAD] Speech Start Detected!")
            except Exception:
                pass

        listen_task = asyncio.create_task(listen())

        # Stream audio in 512-sample (32ms) chunks in simulated real time
        print(f"Streaming {len(audio)/sr:.2f}s audio in real time...")
        chunk_size = 512
        for i in range(0, len(audio), chunk_size):
            chunk = audio[i:i+chunk_size]
            if len(chunk) < chunk_size:
                chunk = np.pad(chunk, (0, chunk_size - len(chunk)))
            await ws.send(chunk.tobytes())
            await asyncio.sleep(0.028)  # Real-time cadence

        # Send trailing silence
        silence_chunk = np.zeros(chunk_size, dtype=np.float32)
        for _ in range(20):  # ~640ms silence to trigger VAD end
            await ws.send(silence_chunk.tobytes())
            await asyncio.sleep(0.028)

        # Wait up to 5s for final results
        for _ in range(10):
            if len(finals_received) >= 1:
                break
            await asyncio.sleep(0.5)

        listen_task.cancel()
        print(f"Summary: {len(interims_received)} interims streamed, {len(finals_received)} final utterances committed.")

async def main():
    # Test 1: Real-time dictation
    await run_test("/Users/shivam/Documents/Mave/asr_wispr_flow/test_speech.wav", task="transcribe")
    # Test 2: Real-time neural translation (French -> English)
    await run_test("/Users/shivam/Documents/Mave/asr_wispr_flow/french_test.wav", task="translate", lang="fr")

if __name__ == "__main__":
    asyncio.run(main())
