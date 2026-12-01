"""Tests for OS-aware installer, preflight checker, and JIT model installer."""

import asyncio
from pathlib import Path
import warnings

import pytest

from os1_orchestrator.installer import Os1Installer


def test_installer_preflight_report():
    installer = Os1Installer(required_disk_gb=4.5)
    report = installer.get_preflight_report()

    assert report.os_platform in ["macOS", "Windows", "Linux", "Android"]
    assert report.total_disk_gb > 0
    assert report.free_disk_gb > 0
    assert report.fallback_offline_ready is True
    assert len(report.installed_models) >= 4
    assert len(report.solution_label) > 0


def test_os_specific_model_filtering():
    installer = Os1Installer()
    report = installer.get_preflight_report()

    # If on macOS, Windows UI Automation should NOT be active
    if report.os_platform == "macOS":
        win_mod = next((m for m in report.available_jit_modules if m.key == "windows_ui_automation"), None)
        assert win_mod is None or win_mod.is_active is False

    # If on Android, desktop automation should NOT be active
    if report.os_platform == "Android":
        mac_mod = next((m for m in report.available_jit_modules if m.key == "macos_accessibility"), None)
        assert mac_mod is None or mac_mod.is_active is False


def test_jit_model_activation_on_teamviewer_intent():
    installer = Os1Installer()

    # Normal prompt does not trigger JIT
    assert installer.check_and_trigger_jit("What is the weather today?") is None

    # TeamViewer / Remote PC prompt triggers JIT
    triggered = installer.check_and_trigger_jit("Can you control my PC over TeamViewer please?")
    assert triggered == "uitars_remote_pc"
    assert "uitars_remote_pc" in installer.installed_jit


def test_installer_cleanup_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".cache" / "pip").mkdir(parents=True)
    (tmp_path / ".cache" / "huggingface" / "hub").mkdir(parents=True)
    installer = Os1Installer(storage_dir=tmp_path / ".mave")
    res = installer.clean_system_space()

    assert res["status"] == "success"
    assert "free_disk_gb" in res
    assert res["os_platform"] in ["macOS", "Windows", "Linux", "Android"]
    # Cached HF/MLX model weights must never be wiped by cleanup
    assert (tmp_path / ".cache" / "huggingface" / "hub").exists()


def test_installer_eta_realtime_calculation(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    installer = Os1Installer(storage_dir=tmp_path / ".mave")
    # Unready state computes positive ETA based on RAM/disk/network
    eta_unready = installer.compute_eta_seconds(
        status="downloading", percent=10, piper_ready=False, brain_ready=False, internet_online=True
    )
    assert isinstance(eta_unready, int) and eta_unready > 0

    # Live measured throughput updates ETA dynamically
    installer._measured_net_mbps = 50.0
    eta_fast = installer.compute_eta_seconds(
        status="downloading", percent=50, piper_ready=True, brain_ready=False, internet_online=True
    )
    assert isinstance(eta_fast, int) and eta_fast < eta_unready

    # Ready / cached state returns 0; error returns None
    assert installer.compute_eta_seconds(status="ready", percent=100, piper_ready=True, brain_ready=True) == 0
    assert installer.compute_eta_seconds(status="idle", percent=0, piper_ready=True, brain_ready=True) == 0
    assert installer.compute_eta_seconds(status="error", percent=20) is None


@pytest.mark.anyio
async def test_installer_cached_fast_completion_and_no_unawaited_warning(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    installer = Os1Installer(storage_dir=tmp_path / ".mave")
    monkeypatch.setattr(installer, "is_piper_ready", lambda: True)
    monkeypatch.setattr(installer, "_has_piper_runtime", lambda: True)
    monkeypatch.setattr(installer, "is_brain_ready", lambda: True)
    monkeypatch.setattr(installer, "is_ollama_ready", lambda: False)
    monkeypatch.setattr(installer, "check_internet", lambda timeout=2.0: True)

    seen_snapshots = []

    async def _async_progress(snapshot):
        seen_snapshots.append(snapshot)

    t0 = time.perf_counter()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        result = await installer.run_autonomous_setup(progress_callback=_async_progress)
        await asyncio.sleep(0.02)
    elapsed_s = time.perf_counter() - t0

    unawaited = [w for w in caught if "was never awaited" in str(w.message)]
    assert unawaited == []
    assert elapsed_s < 2.0
    assert result["status"] == "ready"
    assert result["percent"] == 100
    assert result["eta_seconds"] == 0
    assert len(seen_snapshots) >= 5
