"""Tests for Real Mac, Mobile (Android + iOS), Kiri, Browser, and Sandbox Automation Engines."""

import asyncio
import importlib
import pytest
from fastapi.testclient import TestClient

from os1_orchestrator.browser_agent import browser_agent
from os1_orchestrator.mac_automation import mac_automation
from os1_orchestrator.mobile_automation import mobile_automation
from os1_orchestrator.tool_seeker import NeverSayNoLadder


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OS1_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OS1_CLIENT_TOKEN", "test-token")
    import os1_orchestrator.app as app_module

    importlib.reload(app_module)
    return TestClient(app_module.app, headers={"Authorization": "Bearer test-token"})


def test_mac_automation_queries():
    """Verify real Mac automation queries running apps & frontmost process."""
    front = mac_automation.get_frontmost_app()
    assert isinstance(front, dict)
    assert "app" in front

    apps = mac_automation.list_running_apps()
    assert isinstance(apps, list)

    res = mac_automation.execute_tool("status", {})
    assert "app" in res


def test_mac_automation_input_and_scheme_guards():
    """Verify mac_automation rejects dangerous URL schemes, empty inputs, and invalid coords."""
    assert mac_automation.open_url("javascript:alert(1)")["ok"] is False
    assert mac_automation.open_url("file:///etc/passwd")["ok"] is False
    assert mac_automation.open_url("")["ok"] is False
    assert mac_automation.open_app("-n")["ok"] is False
    assert mac_automation.click_coords(None, None)["ok"] is False
    assert mac_automation.execute_tool("click", {"x": "bad", "y": 10})["ok"] is False


def test_mobile_automation_android_discovery():
    """Verify real Android device discovery and ADB communication."""
    devices = mobile_automation.list_android_devices()
    assert isinstance(devices, list)

    ios_devices = mobile_automation.list_ios_devices()
    assert isinstance(ios_devices, list)

    dev_res = mobile_automation.execute_mobile_tool("devices", {})
    assert dev_res["ok"] is True
    assert "android" in dev_res
    assert "ios" in dev_res


def test_mobile_automation_safety_guards():
    """Verify mobile automation validates inputs and avoids shell injection."""
    assert mobile_automation.android_tap(None, None)["ok"] is False
    assert mobile_automation.run_ios_shortcut("")["ok"] is False
    assert mobile_automation.connect_android_device("")["ok"] is False
    assert mobile_automation.connect_android_device("-bad")["ok"] is False


def test_mobile_api_endpoints(client):
    """Verify /os1/mobile/status and /os1/mac endpoints."""
    resp = client.get("/os1/mobile/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "android_devices" in data
    assert "ios_devices" in data
    assert "available_avds" in data

    mac_resp = client.get("/os1/mac/info")
    assert mac_resp.status_code == 200
    mac_data = mac_resp.json()
    assert mac_data["ok"] is True
    assert "model" in mac_data
    assert "os_version" in mac_data

    shot_resp = client.get("/os1/mac/screenshot")
    assert shot_resp.status_code == 200
    assert shot_resp.headers["content-type"] == "image/jpeg"
    assert len(shot_resp.content) > 1000


def test_kiri_automation_engine_and_api(client):
    """Verify Kiri container engine status, guards, and endpoints (Docker replacement)."""
    from os1_orchestrator.kiri_automation import kiri_automation

    status = kiri_automation.get_status()
    assert isinstance(status, dict)
    assert status["ok"] is True
    assert status["installed"] is True
    assert status["engine"] == "Rust Container Engine (Lightweight MicroVM)"

    # Guard empty / flag-injected container IDs
    assert kiri_automation.stop_container("")["ok"] is False
    assert kiri_automation.remove_container("--help")["ok"] is False
    assert kiri_automation.execute_kiri_tool("logs", {"id": ""})["ok"] is False

    resp = client.get("/os1/kiri/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["running"] is True
    assert "docker.sock" in data["socket"]

    mave_resp = client.get("/mave/kiri/status")
    assert mave_resp.status_code == 200
    assert mave_resp.json()["ok"] is True


def test_browser_agent_and_sandbox_security(monkeypatch):
    """Verify BrowserAgent blocks SSRF/file schemes and sandbox strips parent secrets."""
    assert browser_agent.fetch_and_read("file:///etc/passwd").ok is False
    assert browser_agent.fetch_and_read("http://169.254.169.254/latest/meta-data").ok is False
    assert browser_agent.fetch_and_read("").ok is False

    monkeypatch.setenv("OS1_CLIENT_TOKEN", "super-secret-token-xyz")
    assert NeverSayNoLadder.run_python_in_sandbox("")["ok"] is False

    sb = NeverSayNoLadder.run_python_in_sandbox(
        "import os; print(os.environ.get('OS1_CLIENT_TOKEN', 'CLEAN'))"
    )
    assert sb["ok"] is True
    if sb["sandbox"] == "python_isolated_subprocess":
        assert sb["stdout"] == "CLEAN"

    bench_fail = asyncio.run(
        NeverSayNoLadder.execute_with_benchmark("fail_task", lambda: "bad", lambda v: v == "good", max_retries=2)
    )
    assert bench_fail.passed is False
    assert bench_fail.score == 0.0
