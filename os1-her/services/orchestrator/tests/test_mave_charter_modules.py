"""Comprehensive tests for Mave Architecture:
1. WritingEngine & ContextualGuardian (Grammarly + Calendar/Traffic)
2. ToolSeeker, Sandbox Execution & Anti-Slop
3. SmartSensoryGovernor & SensoryDaemon + Real Apple Vision OCR
4. Mobile-First Primary Brain (DeviceProfiler + ClusterMesh escalation)
5. CosyVoice2 expressive neural synthesis (zero Fish Audio keys)
6. Hierarchical Memory (SQLite FTS5 + Knowledge Graph + Procedural Skills + MemoryDistiller)
7. IoT Hub, Browser Agent, Keyboard Companion & Orchestrator Endpoints
"""

import asyncio
import importlib
import io
import wave

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from os1_orchestrator.browser_agent import BrowserAgent
from os1_orchestrator.cluster_mesh import ClusterMesh, ClusterNode, ModelTier
from os1_orchestrator.cosyvoice2 import CosyVoice2Engine
from os1_orchestrator.guardian import ContextualGuardian, WritingEngine
from os1_orchestrator.iot_hub import IoTHub
from os1_orchestrator.keyboard_companion import KeyboardCompanion
from os1_orchestrator.local_brain_runtime import DeviceProfiler, MOBILE_PRIMARY_MODEL
from os1_orchestrator.memory_distiller import MemoryDistiller
from os1_orchestrator.sensory_daemon import SensoryDaemon
from os1_orchestrator.smart_sensory import SensoryMode, SmartSensoryGovernor
from os1_orchestrator.store import Os1Store
from os1_orchestrator.tool_seeker import (
    NeverSayNoLadder,
    SlopAndHallucinationAuditor,
    ToolSeeker,
)
from os1_orchestrator.vision import run_apple_vision_ocr


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OS1_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OS1_CLIENT_TOKEN", "test-token")
    import os1_orchestrator.app as app_module

    importlib.reload(app_module)
    return TestClient(app_module.app, headers={"Authorization": "Bearer test-token"})


def test_writing_engine_audit():
    raw_text = "teh meeting is tommorow and basically I actually want to seperate it."
    result = WritingEngine.audit_text(raw_text)
    assert result.has_grammar_issues is True
    assert "the" in result.corrected.lower()
    assert "tomorrow" in result.corrected.lower()
    assert "separate" in result.corrected.lower()
    assert len(result.suggestions) >= 2


def test_contextual_guardian_scheduling_feasibility():
    draft = "Let's meet at 5:30 PM on Sunday in Ocean Beach for dinner."
    intent = ContextualGuardian.extract_scheduling_intent(draft)
    assert intent is not None
    assert intent.parsed_hour == 17
    assert intent.parsed_minute == 30
    assert intent.target_day.lower() == "sunday"
    assert "ocean beach" in intent.location.lower()

    existing_events = [
        {
            "id": "cal_test_1",
            "title": "Sunday Dinner with Mom",
            "day": "Sunday",
            "start_time": "16:00",
            "end_time": "17:00",
            "location": "North Beach",
        }
    ]
    feasibility = ContextualGuardian.evaluate_traffic_feasibility(intent, existing_events)
    assert feasibility is not None
    assert feasibility.feasible is False
    assert feasibility.suggested_alternative is not None

    alert = ContextualGuardian.generate_guardian_alert(draft, existing_events)
    assert alert is not None
    assert alert.type == "traffic_warning"
    assert alert.severity == "warning"
    assert alert.actionable_pill is not None


def test_tool_seeker_and_sandbox():
    tools = ToolSeeker.search_tools("transcription")
    assert len(tools) >= 1
    assert any("whisper" in t.name.lower() for t in tools)

    sandbox_res = NeverSayNoLadder.run_python_in_sandbox("print(6 * 7)")
    assert sandbox_res["ok"] is True
    assert sandbox_res["stdout"] == "42"


def test_never_say_no_benchmark_ladder():
    attempts = 0

    def unreliable_action():
        nonlocal attempts
        attempts += 1
        return "perfect_output" if attempts >= 2 else "faulty"

    res = asyncio.run(
        NeverSayNoLadder.execute_with_benchmark(
            "test_task", unreliable_action, lambda v: v == "perfect_output", max_retries=3
        )
    )
    assert res.passed is True
    assert res.iterations == 2


def test_slop_and_hallucination_auditor():
    slop = "As an AI language model, I don't have feelings, but how can I assist you today? Let's dive right in."
    audit = SlopAndHallucinationAuditor.audit_response(slop)
    assert audit.slop_detected is True
    assert "as an ai" not in audit.clean_text.lower()
    assert audit.authenticity_score < 0.6


def test_real_apple_vision_ocr():
    from PIL import ImageFont

    img = Image.new("RGB", (480, 120), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=28)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((24, 36), "MAVE VISION OK", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    elements = run_apple_vision_ocr(buf.getvalue())
    assert len(elements) >= 1
    combined = " ".join(e.text for e in elements).upper()
    assert "MAVE" in combined


def test_smart_sensory_gating_and_daemon():
    gov = SmartSensoryGovernor(mode=SensoryMode.PASSIVE_GATED)
    daemon = SensoryDaemon(governor=gov)
    frame_static = b"test_frame_data_constant_bytes_sample_padding_1234567890" * 10
    _ = daemon.process_frame_bytes(frame_static)
    r2 = daemon.process_frame_bytes(frame_static)
    assert r2["wake_vision_llm"] is False
    assert r2["tokens_saved_estimate"] > 0

    assert gov.evaluate_audio_vad(0.15).wake_audio_engine is False
    assert gov.evaluate_audio_vad(0.85).wake_audio_engine is True


def test_mobile_primary_brain_and_cluster_mesh(tmp_path):
    from os1_orchestrator.local_brain_runtime import LocalBrainRuntime

    profile = DeviceProfiler.probe()
    assert profile.total_ram_gb > 0
    assert profile.recommended_primary_model in (MOBILE_PRIMARY_MODEL, "mlx-community/Qwen2.5-0.5B-Instruct-4bit")

    rt = LocalBrainRuntime(tmp_path)
    assert rt.is_mlx_server_alive() in (True, False)
    assert rt.resolve_local_model_path("mlx-community/Qwen2.5-1.5B-Instruct-4bit")

    mesh = ClusterMesh(primary_device_name="Test Host", runtime=rt)
    order_routine = mesh.evaluate_model_escalation("Tell me a joke about coffee.")
    assert order_routine.target_tier in (ModelTier.DEFAULT_LOCAL, ModelTier.MICRO)

    # Register a 32GB home workstation peer and verify cluster pooling escalates to cluster_distributed
    mesh.register_node(
        ClusterNode(
            device_id="home_server",
            name="Studio Server",
            device_type="server",
            ram_gb=32.0,
            free_disk_gb=200.0,
            endpoint_url="http://127.0.0.1:9999",
        )
    )
    assert mesh.get_cluster_total_ram_gb() >= 36.0
    order_heavy = mesh.evaluate_model_escalation("Run deep reasoning on complex architecture.")
    assert order_heavy.target_tier == ModelTier.CLUSTER_DISTRIBUTED


def test_cosyvoice2_real_piper_fallback_zero_fish_keys():
    engine = CosyVoice2Engine()
    pcm, script = asyncio.run(engine.synthesize("[softly] Hey there. <breath> Ready whenever you are."))
    assert len(pcm) > 100
    assert script.has_whisper is True
    assert any(t.tag == "breath" for t in script.tags)
    wav_bytes = engine.pcm_to_wav(pcm, sample_rate=24000)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 24000


def test_store_fts5_kg_procedural_and_distiller(tmp_path):
    store = Os1Store(tmp_path)
    distiller = MemoryDistiller(store)

    res = distiller.distill_turn(
        "I really love spicy ramen and I promised to call Erin tomorrow. Haha remember when the seagull stole our muffin!",
        user_name="Shivam",
    )
    assert res["memories_added"] >= 3
    assert res["edges_added"] >= 2

    # FTS5 + KG context retrieval
    ctx = store.get_hierarchical_memory_context(query="ramen Erin seagull")
    assert "ramen" in ctx.lower()
    assert "graph" in ctx.lower()

    # Procedural skills persistence
    store.save_procedural_skill("answer_42", "meaning", "python_isolated_subprocess", "print(42)")
    skills = store.find_procedural_skills("meaning")
    assert len(skills) == 1

    # Hard forget purges memory + KG
    deleted = store.forget_memory(query="ramen")
    assert len(deleted) >= 1
    assert len(store.query_kg_neighbors("ramen")) == 0


def test_iot_browser_and_keyboard_companion(tmp_path):
    store = Os1Store(tmp_path)
    kc = KeyboardCompanion(store=store)
    report = kc.inspect_text("Let's meet at 5:30 PM on Sunday in Ocean Beach.", allow_live_routing=False)
    assert report["alert"] is not None

    iot = IoTHub()
    devs = iot.list_devices(run_scan=False)
    assert any(d["device_id"] == "local_mac_controls" for d in devs)

    title, text, links = BrowserAgent._clean_html("<html><title>Mave</title><body><p>Hello world</p></body></html>")
    assert title == "Mave"
    assert "Hello world" in text


def test_orchestrator_endpoints(client):
    assert client.post("/os1/guardian/audit", json={"text": "Let's meet at 5:30 PM on Sunday in Ocean Beach."}).status_code == 200
    assert client.get("/os1/calendar/events").status_code == 200

    cl = client.get("/os1/cluster/status")
    assert cl.status_code == 200
    assert "host_profile" in cl.json()

    reg = client.post(
        "/os1/cluster/register",
        json={"device_id": "iphone_16", "name": "Shivam iPhone", "device_type": "mobile", "ram_gb": 8.0},
    )
    assert reg.status_code == 200
    assert reg.json()["node_count"] >= 2

    assert client.post("/os1/tools/seek", json={"query": "transcription"}).status_code == 200

    sb = client.post("/os1/sandbox/execute", json={"name": "calc", "code": "print(10 + 5)"})
    assert sb.status_code == 200
    assert sb.json()["stdout"] == "15"

    assert client.get("/os1/iot/devices").status_code == 200
    assert client.get("/os1/sensory/status").status_code == 200
    assert client.get("/os1/keyboard/status").status_code == 200
    assert client.get("/os1/notes/feed").status_code == 200
    assert client.get("/os1/memory/graph").status_code == 200


def test_cross_device_pairing_and_mobile_ecosystem(client):
    # 1. Generate pairing PIN
    code_res = client.post("/os1/cluster/pair/code", json={"expires_seconds": 600})
    assert code_res.status_code == 200
    data = code_res.json()
    assert data["ok"] is True
    pin = data["pin"]
    assert len(pin) == 6
    assert "pair_url" in data

    # 2. Verify invalid PIN fails cleanly
    bad_res = client.post("/os1/cluster/pair/verify", json={"pin": "000000", "name": "Fake Node"})
    assert bad_res.status_code == 400

    # 3. Verify valid PIN admits new device into household cluster
    verify_res = client.post(
        "/os1/cluster/pair/verify",
        json={
            "pin": pin,
            "name": "Family iPad Air",
            "device_type": "tablet",
            "ram_gb": 8.0,
            "capabilities": ["voice_client", "touch_companion"],
        },
    )
    assert verify_res.status_code == 200
    admit_data = verify_res.json()
    assert admit_data["ok"] is True
    assert "token" in admit_data
    device_id = admit_data["device_id"]

    # 4. Cluster status reflects paired device
    status_res = client.get("/os1/cluster/status")
    assert status_res.status_code == 200
    devices = status_res.json()["devices"]
    assert any(d["device_id"] == device_id for d in devices)

    # 5. Shared memory sync across cluster
    mem_res = client.post(
        "/os1/cluster/share-memory",
        json={"text": "User loves dark roast coffee in the mornings", "category": "user_preferences"},
    )
    assert mem_res.status_code == 200
    assert mem_res.json()["ok"] is True

    # 6. Unpair device
    unpair_res = client.post("/os1/cluster/pair/unpair", json={"device_id": device_id})
    assert unpair_res.status_code == 200
    assert unpair_res.json()["ok"] is True

    # 7. Mobile PWA manifest & root client shell
    manifest_res = client.get("/manifest.webmanifest")
    assert manifest_res.status_code == 200
    assert manifest_res.json()["short_name"] == "MAVE"

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "MAVE" in root_res.text
