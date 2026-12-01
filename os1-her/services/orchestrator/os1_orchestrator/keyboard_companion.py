"""System-Wide Keyboard Companion, Accessibility Draft Watcher & Wispr Flow Bridge.

Integrates Grammarly-like writing suggestions + Proactive Schedule/Traffic Guardian +
Wispr Flow system-wide auto-paste across macOS applications (Messages, Slack, Mail, Notes, Chrome).
Explicitly skips `AXSecureTextField` and credential managers so password inputs are never touched.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from .calendar_traffic import get_merged_calendar_events
from .guardian import ContextualGuardian, WritingEngine
from .store import Os1Store

log = logging.getLogger("os1.keyboard_companion")

_SENSITIVE_APPS = {"1password", "bitwarden", "lastpass", "dashlane", "keychain access", "passwords"}


class KeyboardCompanion:
    """Monitors active non-password text inputs (when user-enabled) and bridges Wispr Flow."""

    def __init__(self, store: Os1Store, hub: Any = None) -> None:
        self.store = store
        self.hub = hub
        self.enabled: bool = False
        self.record_memories: bool = False
        self._task: Optional[asyncio.Task[None]] = None
        self._last_seen_text: str = ""
        self._last_recorded_text: str = ""
        self._last_alert: Optional[dict[str, Any]] = None
        self._asr_proc: Optional[subprocess.Popen[str]] = None

    @staticmethod
    def read_focused_field_macos() -> dict[str, Any]:
        """Read focused text input via macOS Accessibility (AXUIElement) safely."""
        if sys.platform != "darwin":
            return {"ok": False, "reason": "Accessibility field watcher requires macOS"}
        if not shutil.which("osascript"):
            return {"ok": False, "reason": "osascript unavailable"}

        script = """
        tell application "System Events"
            set frontProc to first process whose frontmost is true
            set appName to name of frontProc
            try
                set focusedEl to value of attribute "AXFocusedUIElement" of frontProc
                set elRole to value of attribute "AXRole" of focusedEl
                set elSubrole to ""
                try
                    set rawSub to value of attribute "AXSubrole" of focusedEl
                    if rawSub is not missing value then set elSubrole to (rawSub as string)
                end try
                if elRole is "AXSecureTextField" or elSubrole is "AXSecureTextField" then
                    return appName & "|||SECURE|||"
                end if
                set elVal to ""
                try
                    set rawVal to value of attribute "AXValue" of focusedEl
                    if rawVal is not missing value then set elVal to (rawVal as string)
                end try
                return appName & "|||" & (elRole as string) & "|||" & elVal
            on error
                return appName & "|||NONE|||"
            end try
        end tell
        """
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=1.2)
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split("|||", 2)
                app_name = parts[0].strip() if parts else "Unknown"
                role = parts[1].strip() if len(parts) > 1 else "NONE"
                val = parts[2] if len(parts) > 2 else ""
                if (
                    role == "SECURE"
                    or "secure" in role.lower()
                    or "password" in role.lower()
                    or app_name.lower() in _SENSITIVE_APPS
                ):
                    return {"ok": True, "app": app_name, "secure": True, "text": ""}
                return {"ok": True, "app": app_name, "secure": False, "role": role, "text": val}
        except Exception as err:
            log.debug("AX field read note: %s", err)
        return {"ok": False, "app": "Unknown", "secure": False, "text": ""}

    def inspect_text(self, text: str, app_name: str = "Active App", allow_live_routing: bool = True) -> dict[str, Any]:
        """Run WritingEngine + ContextualGuardian on draft text."""
        if not text or not text.strip():
            return {
                "app": app_name,
                "text": text,
                "corrected": text,
                "has_grammar_issues": False,
                "suggestions": [],
                "alert": None,
                "timestamp": time.time(),
            }

        audit = WritingEngine.audit_text(text)
        events = get_merged_calendar_events(self.store)
        alert = ContextualGuardian.generate_guardian_alert(
            text, events, allow_live_routing=allow_live_routing, store=self.store
        )
        payload = {
            "app": app_name,
            "text": text,
            "corrected": audit.corrected,
            "has_grammar_issues": audit.has_grammar_issues,
            "suggestions": [
                {"label": s.label, "text": s.text, "diff_summary": s.diff_summary} for s in audit.suggestions
            ],
            "alert": (
                {
                    "type": alert.type,
                    "title": alert.title,
                    "message": alert.message,
                    "speakable_phrase": alert.speakable_phrase,
                    "severity": alert.severity,
                    "actionable_pill": alert.actionable_pill,
                }
                if alert
                else None
            ),
            "timestamp": time.time(),
        }
        self._last_alert = payload
        return payload

    def start(self, record_memories: bool = False) -> dict[str, Any]:
        self.enabled = True
        self.record_memories = record_memories
        try:
            loop = asyncio.get_running_loop()
            if self._task is None or self._task.done():
                self._task = loop.create_task(self._watch_loop())
        except RuntimeError:
            pass
        return self.status()

    def stop(self) -> dict[str, Any]:
        self.enabled = False
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        return self.status()

    def start_wispr_daemon(self) -> dict[str, Any]:
        """Launch unified system-wide asr_wispr_flow hotkey dictation daemon if available."""
        if self._asr_proc and self._asr_proc.poll() is None:
            return {"ok": True, "running": True, "pid": self._asr_proc.pid}
        repo_root = Path(__file__).resolve().parents[4]
        wispr_py = repo_root / "asr_wispr_flow" / ".venv" / "bin" / "python"
        wispr_script = repo_root / "asr_wispr_flow" / "wispr_mac.py"
        if not wispr_py.exists() or not wispr_script.exists():
            return {"ok": False, "error": "asr_wispr_flow runtime not found"}
        try:
            self._asr_proc = subprocess.Popen(
                [str(wispr_py), str(wispr_script)],
                cwd=str(wispr_script.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            return {"ok": True, "running": True, "pid": self._asr_proc.pid}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def stop_wispr_daemon(self) -> dict[str, Any]:
        if self._asr_proc and self._asr_proc.poll() is None:
            self._asr_proc.terminate()
            try:
                self._asr_proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._asr_proc.kill()
        self._asr_proc = None
        return {"ok": True, "running": False}

    async def _watch_loop(self) -> None:
        while self.enabled:
            try:
                snap = await asyncio.to_thread(self.read_focused_field_macos)
                text = (snap.get("text") or "").strip()
                if snap.get("ok") and not snap.get("secure") and text and text != self._last_seen_text:
                    if len(text) >= 10:
                        self._last_seen_text = text
                        app_name = snap.get("app", "Active App")
                        report = await asyncio.to_thread(
                            self.inspect_text, text, app_name, True
                        )
                        if self.record_memories and len(text) >= 30 and text != self._last_recorded_text:
                            self._last_recorded_text = text
                            self.store.add_memory(
                                category="draft_context",
                                summary=f"Typed in {app_name}: {text[:160]}",
                                source="keyboard_companion",
                            )
                        if (report["alert"] or report["has_grammar_issues"]) and self.hub is not None:
                            await self.hub.broadcast({"type": "guardian_alert", **report})
                await asyncio.sleep(1.2)
            except asyncio.CancelledError:
                break
            except Exception as err:
                log.debug("Keyboard companion loop note: %s", err)
                await asyncio.sleep(1.5)

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "record_memories": self.record_memories,
            "wispr_daemon_running": bool(self._asr_proc and self._asr_proc.poll() is None),
            "last_alert": self._last_alert,
        }
