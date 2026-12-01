"""Tests for connectors (UI-TARS, Mobile-Agent, Qwen-VL, BGE), Composio caps, IoT, and ClusterMesh."""

import asyncio
from os1_orchestrator.cluster_mesh import ClusterMesh
from os1_orchestrator.composio_client import ComposioClient
from os1_orchestrator.connectors import (
    BgeMemoryConnector,
    MobileAgentConnector,
    QwenVlConnector,
    UiTarsConnector,
)
from os1_orchestrator.iot_hub import IoTHub
from os1_orchestrator.local_brain_runtime import LocalBrainRuntime


def test_ui_tars_desktop_actions():
    ui_tars = UiTarsConnector()

    act_click = ui_tars.predict_action("Click on Submit button")
    assert act_click.action_type == "click"
    assert act_click.x == 720
    assert act_click.y == 450

    act_type = ui_tars.predict_action("Type 'Hello World' into search")
    assert act_type.action_type == "type"
    assert act_type.text == "Hello World"

    act_path = ui_tars.predict_action("Open downloads folder")
    assert act_path.action_type == "open_path"
    assert act_path.text == "~/Downloads"

    act_scroll = ui_tars.predict_action("Scroll down")
    assert act_scroll.action_type == "scroll"
    assert act_scroll.direction == "down"


def test_mobile_agent_actions():
    mobile = MobileAgentConnector()

    act_app = mobile.predict_action("Open WhatsApp on my phone")
    assert act_app.action_type == "open_app"
    assert act_app.app_id == "com.whatsapp"

    act_sc = mobile.predict_action("Run shortcut Morning Routine")
    assert act_sc.action_type == "ios_shortcut"
    assert act_sc.shortcut_name == "Morning Routine"
    assert act_sc.app_id == "Morning Routine"

    act_tap = mobile.predict_action("Tap center of screen")
    assert act_tap.action_type == "tap"


def test_qwen_vl_connector():
    qwen_vl = QwenVlConnector()
    res = qwen_vl.analyze_image(b"fake_image_bytes")

    assert len(res.detected_text) > 0
    assert len(res.bounding_boxes) >= 1
    assert res.bounding_boxes[0].label == "window_title"


def test_bge_memory_embeddings():
    bge = BgeMemoryConnector()
    v1 = bge.embed_text("My mother lives in Seattle and loves flowers")
    v2 = bge.embed_text("Mom lives in Seattle and likes plants")
    v3 = bge.embed_text("Quantum mechanics and black holes")

    assert len(v1) == 384
    sim_close = bge.cosine_similarity(v1, v2)
    sim_far = bge.cosine_similarity(v1, v3)

    assert sim_close > sim_far


def test_composio_client_safety_caps(monkeypatch):
    """Verify ComposioClient enforces payment unit/USD caps and recipient allowlist before network calls."""
    monkeypatch.setenv("OS1_MAX_PAYMENT_USD", "25.00")
    monkeypatch.setenv("OS1_ALLOWED_RECIPIENTS", "mom@example.com,erin@example.com")
    client = ComposioClient(api_key="test-key")

    # Ambiguous bare `amount` rejected
    r1 = asyncio.run(client.execute_tool("STRIPE_CHARGE", {"amount": 10}))
    assert r1["ok"] is False and r1.get("blocked_by_cap") is True

    # Non-USD rejected
    r2 = asyncio.run(client.execute_tool("STRIPE_CHARGE", {"currency": "EUR", "amount_usd": 10.0}))
    assert r2["ok"] is False and r2.get("blocked_by_cap") is True

    # Over-cap rejected
    r3 = asyncio.run(client.execute_tool("STRIPE_CHARGE", {"currency": "USD", "amount_usd": 40.0}))
    assert r3["ok"] is False and r3.get("blocked_by_cap") is True

    # Unlisted recipient rejected
    r4 = asyncio.run(client.execute_tool("GMAIL_SEND_EMAIL", {"to": "stranger@evil.test"}))
    assert r4["ok"] is False and r4.get("blocked_by_allowlist") is True

    # Empty slug rejected
    r5 = asyncio.run(client.execute_tool("", {}))
    assert r5["ok"] is False


def test_cluster_mesh_pin_lockout_and_token_revocation(tmp_path):
    """Verify cryptographic PIN brute-force lockout and token revocation on unpair."""
    rt = LocalBrainRuntime(tmp_path)
    mesh = ClusterMesh(primary_device_name="Test Host", runtime=rt)

    code_res = mesh.generate_pairing_pin(expires_seconds=300)
    pin = code_res["pin"]
    assert len(pin) == 6 and pin.isdigit()

    # 5 failed guesses invalidate active PINs
    for _ in range(5):
        bad = mesh.verify_pairing_pin("000000", "Attacker")
        assert bad["ok"] is False
    late = mesh.verify_pairing_pin(pin, "Valid Late")
    assert late["ok"] is False

    # Fresh PIN admits node and unpair revokes its token
    pin2 = mesh.generate_pairing_pin(expires_seconds=300)["pin"]
    ok_res = mesh.verify_pairing_pin(pin2, "Valid iPad")
    assert ok_res["ok"] is True
    tok = ok_res["token"]
    did = ok_res["device_id"]
    assert tok in mesh._paired_tokens
    assert mesh.unpair_node(did) is True
    assert tok not in mesh._paired_tokens


def test_iot_hub_validation(monkeypatch):
    import subprocess
    import sys

    hub = IoTHub()
    assert hub.publish_mqtt("", 1883, "home/light", "on")["ok"] is False
    assert hub.publish_mqtt("127.0.0.1", 1883, "", "on")["ok"] is False
    assert hub.execute_command("local_mac", "set_volume", "not-a-number")["ok"] is False
    assert hub.execute_command("192.168.1.50", "")["ok"] is False

    if sys.platform == "darwin":
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if len(calls) == 1:
                return subprocess.CompletedProcess(cmd, 0, stdout="not_running\n", stderr="")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="accessibility denied")

        monkeypatch.setattr("os1_orchestrator.iot_hub.subprocess.run", fake_run)
        res = hub.execute_command("local_mac", "play_pause")
        assert len(calls) == 2
        assert res["ok"] is False
        assert "accessibility denied" in res["error"]
