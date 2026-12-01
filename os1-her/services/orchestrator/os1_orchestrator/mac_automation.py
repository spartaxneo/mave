"""OS1 Native Mac Computer Automation Engine.

Provides real, bounded automation on macOS without external mock bridges:
1. Application launching and activation (`open -a`, AppKit NSWorkspace, AppleScript)
2. Keystrokes & typing via AppleScript System Events (`on run argv`, injection-safe)
3. Real native coordinate mouse clicks via Quartz / CoreGraphics
4. Real display screencapture via macOS screencapture
5. Cached hardware, display & frontmost application state inspection
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger("os1.mac_automation")

_BLOCKED_URL_SCHEMES = {"javascript", "data", "vbscript", "file"}


class MacAutomationEngine:
    """Direct macOS desktop automation runtime."""

    def __init__(self) -> None:
        self.is_macos = os.uname().sysname == "Darwin"
        self._quartz_available = False
        self._appkit_available = False
        self._static_info_cache: dict[str, str] | None = None
        self._resolution_cache: tuple[float, str] | None = None
        self._battery_cache: tuple[float, str] | None = None
        try:
            import Quartz  # noqa: F401

            self._quartz_available = True
        except ImportError:
            pass
        try:
            import AppKit  # noqa: F401

            self._appkit_available = True
        except ImportError:
            pass

    def get_frontmost_app(self) -> dict[str, Any]:
        """Query currently active application and window on macOS."""
        if not self.is_macos:
            return {"ok": False, "app": "Unknown", "window": "", "error": "macOS required"}

        if self._appkit_available:
            try:
                import AppKit
                import objc

                with objc.autorelease_pool():
                    front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
                    if front is not None:
                        app_name = str(front.localizedName() or "Desktop")
                        pid = int(front.processIdentifier())
                        win_name = ""
                        if self._quartz_available:
                            import Quartz

                            opts = (
                                Quartz.kCGWindowListOptionOnScreenOnly
                                | Quartz.kCGWindowListExcludeDesktopElements
                            )
                            wins = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
                            for w in wins:
                                if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer", 0) == 0:
                                    title = w.get("kCGWindowName") or ""
                                    if title:
                                        win_name = str(title)
                                        break
                        return {"ok": True, "app": app_name, "window": win_name}
            except Exception as err:
                log.debug("AppKit frontmost query fallback: %s", err)

        if not shutil.which("osascript"):
            return {"ok": False, "app": "Unknown", "window": "", "error": "osascript not available"}

        script = '''
        tell application "System Events"
            set frontProc to first process whose frontmost is true
            set procName to name of frontProc
            set winTitle to ""
            try
                set winTitle to name of window 1 of frontProc
            end try
            return procName & "|||" & winTitle
        end tell
        '''
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split("|||")
                app_name = parts[0].strip()
                win_name = parts[1].strip() if len(parts) > 1 else ""
                return {"ok": True, "app": app_name, "window": win_name}
            return {"ok": False, "app": "Desktop", "window": "", "error": res.stderr.strip() or "osascript failed"}
        except Exception as err:
            log.warning("get_frontmost_app failed: %s", err)
            return {"ok": False, "app": "Desktop", "window": "", "error": str(err)}

    def list_running_apps(self) -> list[str]:
        """List running GUI application processes on macOS."""
        if not self.is_macos:
            return []

        if self._appkit_available:
            try:
                import AppKit
                import objc

                with objc.autorelease_pool():
                    apps = AppKit.NSWorkspace.sharedWorkspace().runningApplications()
                    regular_policy = getattr(AppKit, "NSApplicationActivationPolicyRegular", 0)
                    names = [
                        str(a.localizedName())
                        for a in apps
                        if a.activationPolicy() == regular_policy and a.localizedName()
                    ]
                    if names:
                        return names
            except Exception as err:
                log.debug("AppKit list_running_apps fallback: %s", err)

        if not shutil.which("osascript"):
            return []

        script = 'tell application "System Events" to get name of every application process whose background only is false'
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
            if res.returncode == 0 and res.stdout.strip():
                return [app.strip() for app in res.stdout.strip().split(",") if app.strip()]
        except Exception as err:
            log.warning("list_running_apps failed: %s", err)
        return []

    def open_app(self, app_name: str) -> dict[str, Any]:
        """Launch or activate an application on macOS."""
        if not self.is_macos:
            return {"ok": False, "error": "open -a requires macOS"}
        clean_name = app_name.strip()
        if not clean_name or clean_name.startswith("-") or "\n" in clean_name or "\r" in clean_name:
            return {"ok": False, "error": "Invalid application name"}

        try:
            res = subprocess.run(["open", "-a", clean_name], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return {"ok": True, "action": "open_app", "app": clean_name}
            return {"ok": False, "error": res.stderr.strip() or f"Failed to open {clean_name}"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def open_url(self, url: str) -> dict[str, Any]:
        """Open a validated HTTP(S)/mailto URL in the user's default macOS browser."""
        if not self.is_macos:
            return {"ok": False, "error": "open requires macOS"}
        clean_url = url.strip()
        if not clean_url or clean_url.startswith("-") or any(c in clean_url for c in ("\n", "\r", "\x00")):
            return {"ok": False, "error": "Invalid URL"}

        parsed_raw = urlparse(clean_url)
        if parsed_raw.scheme and parsed_raw.scheme.lower() in _BLOCKED_URL_SCHEMES:
            return {"ok": False, "error": f"Blocked URL scheme: {parsed_raw.scheme}"}

        if not clean_url.startswith(("http://", "https://", "mailto:")):
            clean_url = f"https://{clean_url}"

        parsed = urlparse(clean_url)
        if parsed.scheme.lower() not in ("http", "https", "mailto") or not parsed.netloc and parsed.scheme != "mailto":
            return {"ok": False, "error": f"Invalid URL: {url}"}

        try:
            res = subprocess.run(["open", clean_url], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "action": "open_url", "url": clean_url}
            return {"ok": False, "error": res.stderr.strip() or f"Failed to open URL ({res.returncode})"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def open_path(self, target_path: str) -> dict[str, Any]:
        """Reveal or open a local path in Finder."""
        if not self.is_macos:
            return {"ok": False, "error": "open requires macOS"}
        if not target_path or not target_path.strip():
            return {"ok": False, "error": "Path cannot be empty"}
        p = Path(os.path.expanduser(target_path.strip())).resolve()
        if not p.exists():
            return {"ok": False, "error": f"Path does not exist: {target_path}"}

        try:
            res = subprocess.run(["open", str(p)], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "action": "open_path", "path": str(p)}
            return {"ok": False, "error": res.stderr.strip() or f"Failed to open path ({res.returncode})"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def type_text(self, text: str) -> dict[str, Any]:
        """Type text into the frontmost macOS application safely via argv."""
        if not self.is_macos or not shutil.which("osascript"):
            return {"ok": False, "error": "osascript not available"}
        if not text:
            return {"ok": False, "error": "Text cannot be empty"}

        script = 'on run argv\ntell application "System Events" to keystroke (item 1 of argv)\nend run'
        try:
            res = subprocess.run(
                ["osascript", "-e", script, "--", text],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0:
                return {"ok": True, "action": "type_text", "chars": len(text)}
            return {"ok": False, "error": res.stderr.strip() or "osascript keystroke failed"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def press_key(self, key: str, modifiers: list[str] | None = None) -> dict[str, Any]:
        """Press a special key or keyboard shortcut on macOS."""
        if not self.is_macos or not shutil.which("osascript"):
            return {"ok": False, "error": "osascript not available"}
        if not key or not key.strip():
            return {"ok": False, "error": "Key cannot be empty"}

        mods = modifiers or []
        mod_names: list[str] = []
        for m in mods:
            low = str(m).lower()
            if "cmd" in low or "command" in low:
                mod_names.append("command down")
            elif "shift" in low:
                mod_names.append("shift down")
            elif "opt" in low or "alt" in low:
                mod_names.append("option down")
            elif "ctrl" in low or "control" in low:
                mod_names.append("control down")
        mod_clause = f" using {{{', '.join(dict.fromkeys(mod_names))}}}" if mod_names else ""

        key_code_map = {
            "return": 36, "enter": 36, "tab": 48, "space": 49, "backspace": 51,
            "delete": 51, "escape": 53, "esc": 53, "home": 115, "pageup": 116,
            "end": 119, "pagedown": 121, "left": 123, "right": 124,
            "down": 125, "up": 126,
            "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
            "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
        }

        low_key = key.strip().lower()
        if low_key in key_code_map:
            script = f'tell application "System Events" to key code {key_code_map[low_key]}{mod_clause}'
            cmd = ["osascript", "-e", script]
        else:
            script = f'on run argv\ntell application "System Events" to keystroke (item 1 of argv){mod_clause}\nend run'
            cmd = ["osascript", "-e", script, "--", key]

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return {"ok": True, "action": "press_key", "key": key, "modifiers": mods}
            return {"ok": False, "error": res.stderr.strip() or "osascript press_key failed"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def click_coords(self, x: int | None, y: int | None, clicks: int = 1) -> dict[str, Any]:
        """Click native screen coordinates using CoreGraphics/Quartz."""
        if not self.is_macos:
            return {"ok": False, "error": "CoreGraphics click only available on macOS"}
        if x is None or y is None:
            return {"ok": False, "error": "Click coordinates (x, y) are required"}
        try:
            ix = int(x)
            iy = int(y)
            iclicks = max(1, min(5, int(clicks)))
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid click coordinates: ({x}, {y})"}

        if self._quartz_available:
            try:
                import Quartz

                point = Quartz.CGPoint(ix, iy)
                for _ in range(iclicks):
                    down = Quartz.CGEventCreateMouseEvent(
                        None, Quartz.kCGEventLeftMouseDown, point, Quartz.kCGMouseButtonLeft
                    )
                    up = Quartz.CGEventCreateMouseEvent(
                        None, Quartz.kCGEventLeftMouseUp, point, Quartz.kCGMouseButtonLeft
                    )
                    if down is None or up is None:
                        raise RuntimeError("Quartz mouse event unavailable (check Accessibility permission)")
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
                    time.sleep(0.03)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
                    time.sleep(0.04)
                return {"ok": True, "action": "click", "x": ix, "y": iy, "clicks": iclicks, "engine": "quartz"}
            except Exception as err:
                log.warning("Quartz click failed, falling back to AppleScript: %s", err)

        if not shutil.which("osascript"):
            return {"ok": False, "error": "Neither Quartz nor osascript available for click"}

        script = f'tell application "System Events" to click at {{{ix}, {iy}}}'
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=4)
            out: dict[str, Any] = {"ok": res.returncode == 0, "x": ix, "y": iy, "engine": "applescript"}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or "AppleScript click failed"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def take_screenshot(self, output_path: str = "/tmp/os1_screen_capture.jpg") -> dict[str, Any]:
        """Capture live display screenshot."""
        if not shutil.which("screencapture"):
            return {"ok": False, "error": "screencapture binary not found"}
        if not output_path or output_path.startswith("-"):
            return {"ok": False, "error": "Invalid screenshot output path"}

        try:
            res = subprocess.run(["screencapture", "-x", "-t", "jpg", output_path], capture_output=True, timeout=5)
            p = Path(output_path)
            if res.returncode == 0 and p.exists() and p.stat().st_size > 0:
                return {"ok": True, "path": output_path, "bytes": p.stat().st_size}
            err_msg = res.stderr.decode("utf-8", errors="ignore").strip()
            return {"ok": False, "error": err_msg or "Screen capture failed or permission not granted"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def get_screenshot_bytes(self) -> bytes | None:
        """Capture live Mac desktop frame and return JPEG bytes (with honest diagnostic frame if restricted)."""
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="mave_screen_", suffix=".jpg", delete=False) as tf:
                tmp_path = tf.name
            res = self.take_screenshot(tmp_path)
            if res.get("ok"):
                p = Path(tmp_path)
                if p.exists() and p.stat().st_size > 0:
                    return p.read_bytes()
        except Exception as err:
            log.warning("get_screenshot_bytes failed: %s", err)
        finally:
            if tmp_path:
                try:
                    Path(tmp_path).unlink(missing_ok=True)
                except Exception:
                    pass

        # Honest diagnostic fallback when headless or Screen Recording permission is absent
        try:
            import io
            from PIL import Image, ImageDraw

            front = self.get_frontmost_app()
            active = front.get("app", "Desktop")
            img = Image.new("RGB", (1280, 800), color=(24, 19, 18))
            draw = ImageDraw.Draw(img)
            draw.rectangle([10, 10, 1270, 790], outline=(205, 79, 51), width=3)
            draw.text(
                (40, 40),
                f"MAVE Desktop Surface · Screen capture unavailable (grant Screen Recording permission)\nActive app: {active}",
                fill=(255, 253, 249),
            )
            bio = io.BytesIO()
            img.save(bio, format="JPEG", quality=85)
            return bio.getvalue()
        except Exception:
            return None

    def _get_static_hardware_info(self) -> dict[str, str]:
        if self._static_info_cache is not None:
            return self._static_info_cache

        model = "Apple Mac"
        chip = "Apple Silicon" if os.uname().machine == "arm64" else os.uname().machine
        os_ver = "macOS"

        mac_ver = platform.mac_ver()[0]
        if mac_ver:
            os_ver = f"macOS {mac_ver}"
        else:
            try:
                res = subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True, timeout=2)
                if res.returncode == 0 and res.stdout.strip():
                    os_ver = f"macOS {res.stdout.strip()}"
            except Exception:
                pass

        try:
            res = subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=2)
            if res.returncode == 0 and res.stdout.strip():
                raw_model = res.stdout.strip()
                prefixes = (
                    ("MacBookAir", "MacBook Air"),
                    ("MacBookPro", "MacBook Pro"),
                    ("Macmini", "Mac mini"),
                    ("iMac", "iMac"),
                    ("MacStudio", "Mac Studio"),
                    ("MacPro", "Mac Pro"),
                )
                matched = next((f"{label} ({raw_model})" for pref, label in prefixes if pref in raw_model), raw_model)
                model = matched
        except Exception:
            pass

        try:
            res = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=2)
            if res.returncode == 0 and res.stdout.strip():
                chip = res.stdout.strip()
        except Exception:
            pass

        self._static_info_cache = {"model": model, "chip": chip, "os_version": os_ver}
        return self._static_info_cache

    def _get_display_resolution(self) -> str:
        now = time.monotonic()
        if self._resolution_cache and (now - self._resolution_cache[0]) < 60.0:
            return self._resolution_cache[1]

        resolution = "Retina Display"
        if self._quartz_available:
            try:
                import Quartz

                bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
                w = int(bounds.size.width)
                h = int(bounds.size.height)
                if w > 0 and h > 0:
                    resolution = f"{w} x {h}"
                    self._resolution_cache = (now, resolution)
                    return resolution
            except Exception:
                pass

        try:
            res = subprocess.run(["system_profiler", "SPDisplaysDataType"], capture_output=True, text=True, timeout=3)
            res_matches = re.findall(r"Resolution:\s*([^\n]+)", res.stdout)
            if res_matches:
                resolution = " · ".join([r.strip() for r in res_matches[:2]])
        except Exception:
            pass

        self._resolution_cache = (now, resolution)
        return resolution

    def _get_battery_info(self) -> str:
        now = time.monotonic()
        if self._battery_cache and (now - self._battery_cache[0]) < 10.0:
            return self._battery_cache[1]

        battery = "AC Power"
        try:
            res = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=2)
            m = re.search(r"(\d+%);\s*([^;]+)", res.stdout)
            if m:
                battery = f"{m.group(1)} ({m.group(2).strip()})"
        except Exception:
            pass

        self._battery_cache = (now, battery)
        return battery

    def get_mac_info(self) -> dict[str, Any]:
        """Retrieve real Mac system hardware, OS version, display and battery metrics."""
        static = self._get_static_hardware_info()
        frontmost = self.get_frontmost_app()

        return {
            "ok": True,
            "platform": "macOS",
            "model": static["model"],
            "chip": static["chip"],
            "os_version": static["os_version"],
            "arch": os.uname().machine,
            "battery": self._get_battery_info(),
            "resolution": self._get_display_resolution(),
            "hostname": os.uname().nodename,
            "user": os.environ.get("USER", "user"),
            "frontmost": frontmost,
            "quartz_active": self._quartz_available or shutil.which("osascript") is not None,
        }

    def execute_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatcher matching Cua Driver / MCP computer-use signatures."""
        t = tool.lower()
        if t in ("open_app", "launch_app"):
            return self.open_app(str(arguments.get("app") or arguments.get("name") or ""))
        elif t in ("open_url", "browser_open"):
            return self.open_url(str(arguments.get("url") or ""))
        elif t in ("open_path", "reveal_in_finder"):
            return self.open_path(str(arguments.get("path") or ""))
        elif t in ("type_text", "type", "keystroke"):
            return self.type_text(str(arguments.get("text") or arguments.get("value") or ""))
        elif t in ("press_key", "key", "hotkey"):
            return self.press_key(str(arguments.get("key") or ""), arguments.get("modifiers") or [])
        elif t in ("click", "click_coords", "mouse_click"):
            return self.click_coords(arguments.get("x", 100), arguments.get("y", 100), arguments.get("clicks", 1))
        elif t in ("screenshot", "take_screenshot"):
            return self.take_screenshot(str(arguments.get("path") or "/tmp/os1_screen_capture.jpg"))
        elif t in ("frontmost", "active_window", "status"):
            return self.get_frontmost_app()
        elif t in ("mac_info", "info", "sys_info"):
            return self.get_mac_info()
        elif t in ("list_apps", "running_apps"):
            return {"ok": True, "apps": self.list_running_apps()}
        else:
            return {"ok": False, "error": f"Unknown computer tool: {tool}"}


MacAutomation = MacAutomationEngine
mac_automation = MacAutomationEngine()
