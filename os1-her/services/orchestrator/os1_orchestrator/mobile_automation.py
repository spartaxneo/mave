"""OS1 Mobile Automation Engine: Real Android (ADB) and iOS (Shortcuts & Simulator) Automation.

Features:
1. Android Automation:
   - Real device and emulator discovery (`adb devices -l`)
   - High-speed native display capture (`adb exec-out screencap -p`)
   - Real screen touch gestures (`input tap`, `input swipe`)
   - Shell-safe text entry (`input text` via shlex quoting)
   - Hardware key injection (`input keyevent` HOME, BACK, POWER, ENTER, RECENTS)
   - App launching (`am start`, `monkey`)
   - Honest device diagnostics (Battery level, screen resolution, OS version)

2. iOS Automation:
   - Apple Shortcuts execution (`shortcuts run`, passing input via `--input-path` temp file)
   - Continuity Camera & iOS device discovery
   - Simulator application launching & URL routing (`xcrun simctl`)
"""

from __future__ import annotations

import base64
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("os1.mobile_automation")


class MobileAutomationEngine:
    """Unified Android & iOS Mobile Automation Engine."""

    def __init__(self) -> None:
        self.adb_path = self._locate_adb()
        self.emulator_path = self._locate_emulator()
        self.shortcuts_path = shutil.which("shortcuts") or "/usr/bin/shortcuts"
        self.simctl_path = shutil.which("simctl")
        self.xcrun_path = shutil.which("xcrun")
        self._shortcuts_cache: tuple[float, list[str]] | None = None
        self._simulators_cache: tuple[float, list[dict[str, Any]]] | None = None

    def _simctl_cmd(self, *args: str) -> list[str] | None:
        if self.simctl_path:
            return [self.simctl_path, *args]
        if self.xcrun_path:
            return [self.xcrun_path, "simctl", *args]
        return None

    def _locate_adb(self) -> str | None:
        """Find ADB binary on macOS or Linux."""
        candidates = [
            shutil.which("adb"),
            os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
            os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
            "/usr/local/bin/adb",
            "/opt/homebrew/bin/adb",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    def _locate_emulator(self) -> str | None:
        """Find Android emulator binary."""
        candidates = [
            shutil.which("emulator"),
            os.path.expanduser("~/Library/Android/sdk/emulator/emulator"),
            os.path.expanduser("~/Android/Sdk/emulator/emulator"),
            "/usr/local/share/android-sdk/emulator/emulator",
            "/opt/homebrew/share/android-sdk/emulator/emulator",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    # =========================================================================
    # Android Automation (Real via ADB)
    # =========================================================================

    def list_android_devices(self) -> list[dict[str, Any]]:
        """List all connected Android devices, emulators, and their diagnostics."""
        if not self.adb_path:
            return []

        devices: list[dict[str, Any]] = []
        try:
            res = subprocess.run([self.adb_path, "devices", "-l"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                lines = res.stdout.strip().splitlines()
                for line in lines[1:]:
                    line = line.strip()
                    if not line:
                        continue
                    parts = re.split(r"\s+", line)
                    if len(parts) < 2:
                        continue
                    dev_id = parts[0]
                    status = parts[1]
                    if status != "device":
                        devices.append({
                            "id": dev_id,
                            "platform": "Android",
                            "model": "Android Device",
                            "os_version": "unknown",
                            "status": status,
                            "battery": None,
                            "resolution": "unknown",
                            "is_emulator": "emulator" in dev_id,
                        })
                        continue

                    model, os_ver = self._get_android_identity(dev_id)
                    battery = self._get_android_battery(dev_id)
                    res_wh = self._get_android_screen_size(dev_id)

                    devices.append({
                        "id": dev_id,
                        "platform": "Android",
                        "model": model or "Android Device",
                        "os_version": f"Android {os_ver}" if os_ver else "Android",
                        "status": status,
                        "battery": battery,
                        "resolution": res_wh or "unknown",
                        "is_emulator": "emulator" in dev_id or "gphone" in (model or "").lower(),
                    })
        except Exception as err:
            log.warning("list_android_devices failed: %s", err)
        return devices

    def _get_android_identity(self, device_id: str) -> tuple[str, str]:
        if not self.adb_path:
            return "", ""
        try:
            res = subprocess.run(
                [
                    self.adb_path,
                    "-s",
                    device_id,
                    "shell",
                    "getprop ro.product.model; echo ---; getprop ro.build.version.release",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and "---" in res.stdout:
                model_part, ver_part = res.stdout.split("---", 1)
                return model_part.strip(), ver_part.strip()
        except Exception:
            pass
        return "", ""

    def _get_android_prop(self, device_id: str, prop: str) -> str:
        if not self.adb_path:
            return ""
        try:
            res = subprocess.run(
                [self.adb_path, "-s", device_id, "shell", "getprop", shlex.quote(prop)],
                capture_output=True,
                text=True,
                timeout=2,
            )
            return res.stdout.strip()
        except Exception:
            return ""

    def _get_android_battery(self, device_id: str) -> int | None:
        if not self.adb_path:
            return None
        try:
            res = subprocess.run(
                [self.adb_path, "-s", device_id, "shell", "dumpsys", "battery"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            m = re.search(r"level:\s*(\d+)", res.stdout)
            if m:
                return int(m.group(1))
        except Exception:
            pass
        return None

    def _get_android_screen_size(self, device_id: str) -> str:
        if not self.adb_path:
            return "unknown"
        try:
            res = subprocess.run(
                [self.adb_path, "-s", device_id, "shell", "wm", "size"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            m = re.search(r"(\d+x\d+)", res.stdout)
            if m:
                return m.group(1)
        except Exception:
            pass
        return "unknown"

    def android_screenshot(self, device_id: str | None = None) -> bytes | None:
        """Capture real screen frame from Android device or emulator."""
        if not self.adb_path:
            return None
        target = device_id or self._default_android_device()
        if not target:
            return None

        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "exec-out", "screencap", "-p"],
                capture_output=True,
                timeout=5,
            )
            if res.returncode == 0 and len(res.stdout) > 1000:
                return res.stdout
        except Exception as err:
            log.warning("android_screenshot failed: %s", err)
        return None

    def android_tap(self, x: int | None, y: int | None, device_id: str | None = None) -> dict[str, Any]:
        """Perform real tap gesture at (x, y) coordinates."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB not found"}
        if x is None or y is None:
            return {"ok": False, "error": "Tap coordinates (x, y) are required"}
        try:
            ix, iy = int(x), int(y)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid tap coordinates: ({x}, {y})"}

        target = device_id or self._default_android_device()
        if not target:
            return {"ok": False, "error": "No Android device connected"}

        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "shell", "input", "tap", str(ix), str(iy)],
                capture_output=True,
                text=True,
                timeout=4,
            )
            out: dict[str, Any] = {"ok": res.returncode == 0, "device": target, "action": "tap", "x": ix, "y": iy}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or res.stdout.strip() or "ADB tap failed"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def android_swipe(
        self,
        x1: int | None,
        y1: int | None,
        x2: int | None,
        y2: int | None,
        duration_ms: int = 300,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        """Perform real swipe gesture on Android."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB not found"}
        if None in (x1, y1, x2, y2):
            return {"ok": False, "error": "Swipe coordinates (x1, y1, x2, y2) are required"}
        try:
            ix1, iy1, ix2, iy2 = int(x1), int(y1), int(x2), int(y2)  # type: ignore[arg-type]
            dur = max(50, min(5000, int(duration_ms)))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Invalid swipe parameters"}

        target = device_id or self._default_android_device()
        if not target:
            return {"ok": False, "error": "No Android device connected"}

        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "shell", "input", "swipe", str(ix1), str(iy1), str(ix2), str(iy2), str(dur)],
                capture_output=True,
                text=True,
                timeout=6,
            )
            out: dict[str, Any] = {
                "ok": res.returncode == 0,
                "device": target,
                "action": "swipe",
                "from": [ix1, iy1],
                "to": [ix2, iy2],
            }
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or res.stdout.strip() or "ADB swipe failed"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def android_type_text(self, text: str, device_id: str | None = None) -> dict[str, Any]:
        """Type text into active input field on Android safely."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB not found"}
        if not text:
            return {"ok": False, "error": "Text cannot be empty"}
        target = device_id or self._default_android_device()
        if not target:
            return {"ok": False, "error": "No Android device connected"}

        # ADB passes shell args through sh -c; encode spaces as %s then shlex.quote to prevent shell injection.
        adb_encoded = text.replace(" ", "%s")
        quoted = shlex.quote(adb_encoded)
        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "shell", "input", "text", quoted],
                capture_output=True,
                text=True,
                timeout=5,
            )
            out: dict[str, Any] = {"ok": res.returncode == 0, "device": target, "action": "type_text", "chars": len(text)}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or res.stdout.strip() or "ADB input text failed"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def android_press_key(self, key: str | int, device_id: str | None = None) -> dict[str, Any]:
        """Press physical / virtual hardware keys on Android."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB not found"}
        target = device_id or self._default_android_device()
        if not target:
            return {"ok": False, "error": "No Android device connected"}

        key_map = {
            "home": 3, "back": 4, "call": 5, "endcall": 6, "volume_up": 24,
            "volume_down": 25, "power": 26, "camera": 27, "clear": 28,
            "enter": 66, "del": 67, "delete": 67, "tab": 61, "space": 62,
            "app_switch": 187, "recents": 187, "menu": 82,
        }

        raw_key = str(key).strip()
        code = key_map.get(raw_key.lower(), raw_key)
        code_str = str(code)
        if not re.fullmatch(r"[A-Za-z0-9_]+", code_str):
            return {"ok": False, "error": f"Invalid Android keycode: {key}"}

        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "shell", "input", "keyevent", code_str],
                capture_output=True,
                text=True,
                timeout=4,
            )
            out: dict[str, Any] = {"ok": res.returncode == 0, "device": target, "action": "keyevent", "keycode": code}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or res.stdout.strip() or "ADB keyevent failed"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def android_open_app(self, app_or_url: str, device_id: str | None = None) -> dict[str, Any]:
        """Launch app or URL on Android safely."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB not found"}
        clean = app_or_url.strip()
        if not clean:
            return {"ok": False, "error": "App package or URL cannot be empty"}
        target = device_id or self._default_android_device()
        if not target:
            return {"ok": False, "error": "No Android device connected"}

        low = clean.lower()
        if low.startswith(("http://", "https://")):
            cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", shlex.quote(clean)]
        elif low in ("browser", "chrome"):
            cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", "https://www.google.com"]
        elif low in ("settings", "preferences"):
            cmd = ["am", "start", "-a", "android.settings.SETTINGS"]
        elif low in ("dialer", "phone", "call"):
            cmd = ["am", "start", "-a", "android.intent.action.DIAL"]
        elif low in ("camera", "cam"):
            cmd = ["am", "start", "-a", "android.media.action.IMAGE_CAPTURE"]
        else:
            if not re.fullmatch(r"[A-Za-z0-9._]+", clean):
                return {"ok": False, "error": f"Invalid Android package name: {clean}"}
            cmd = ["monkey", "-p", clean, "-c", "android.intent.category.LAUNCHER", "1"]

        try:
            res = subprocess.run([self.adb_path, "-s", target, "shell", *cmd], capture_output=True, text=True, timeout=5)
            combined = f"{res.stdout}\n{res.stderr}".strip()
            failed = res.returncode != 0 or "Error:" in combined or "No activities found" in combined
            out: dict[str, Any] = {"ok": not failed, "device": target, "action": "open_app", "target": clean}
            if failed:
                out["error"] = combined or "Failed to launch target on Android"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def _default_android_device(self) -> str | None:
        devs = self.list_android_devices()
        online = [d for d in devs if d.get("status") == "device"]
        return online[0]["id"] if online else None

    # =========================================================================
    # iOS Automation (Shortcuts & Simulator & Continuity)
    # =========================================================================

    def list_ios_devices(self) -> list[dict[str, Any]]:
        """List connected iOS devices and available automation hooks."""
        devices: list[dict[str, Any]] = []

        # 1. Check for Continuity Camera iPhone
        try:
            import AVFoundation
            import objc

            with objc.autorelease_pool():
                discovery = AVFoundation.AVCaptureDevice.DiscoverySession.alloc().initWithDeviceTypes_mediaType_position_(
                    [AVFoundation.AVCaptureDeviceTypeBuiltInWideAngleCamera, AVFoundation.AVCaptureDeviceTypeExternal],
                    AVFoundation.AVMediaTypeVideo,
                    AVFoundation.AVCaptureDevicePositionUnspecified,
                )
                for d in discovery.devices():
                    name = str(d.localizedName())
                    if "iphone" in name.lower():
                        devices.append({
                            "id": f"ios_continuity_{name.lower().replace(' ', '_')}",
                            "platform": "iOS",
                            "model": name,
                            "status": "connected (Continuity)",
                            "continuity_camera": True,
                            "battery": None,
                        })
        except Exception:
            pass

        # 2. Check for iOS Shortcuts
        shortcuts = self.list_ios_shortcuts()
        if shortcuts:
            devices.append({
                "id": "ios_apple_shortcuts",
                "platform": "iOS / macOS",
                "model": "Apple Shortcuts Runtime",
                "status": "ready",
                "shortcuts_count": len(shortcuts),
                "shortcuts": shortcuts,
            })

        return devices

    def list_ios_shortcuts(self) -> list[str]:
        """List installed Apple Shortcuts capable of iOS / macOS execution."""
        now = time.monotonic()
        if self._shortcuts_cache and (now - self._shortcuts_cache[0]) < 10.0:
            return list(self._shortcuts_cache[1])

        if not os.path.exists(self.shortcuts_path):
            return []
        items: list[str] = []
        try:
            res = subprocess.run([self.shortcuts_path, "list"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                items = [s.strip() for s in res.stdout.strip().splitlines() if s.strip()]
        except Exception:
            pass
        self._shortcuts_cache = (now, items)
        return list(items)

    def run_ios_shortcut(self, shortcut_name: str, input_text: str = "") -> dict[str, Any]:
        """Run an Apple Shortcut directly (`-i` passes a temporary input file path)."""
        if not os.path.exists(self.shortcuts_path):
            return {"ok": False, "error": "shortcuts binary not available"}
        clean_name = shortcut_name.strip()
        if not clean_name:
            return {"ok": False, "error": "Shortcut name cannot be empty"}

        cmd = [self.shortcuts_path, "run", clean_name]
        tmp_input_path: str | None = None
        try:
            if input_text:
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
                    tf.write(input_text)
                    tmp_input_path = tf.name
                cmd.extend(["-i", tmp_input_path])

            res = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
            return {
                "ok": res.returncode == 0,
                "shortcut": clean_name,
                "output": res.stdout.strip(),
                "error": res.stderr.strip() if res.returncode != 0 else None,
            }
        except Exception as err:
            return {"ok": False, "error": str(err)}
        finally:
            if tmp_input_path:
                try:
                    Path(tmp_input_path).unlink(missing_ok=True)
                except Exception:
                    pass

    def list_android_avds(self) -> list[str]:
        """List all configured Android Virtual Devices (AVDs)."""
        if not self.emulator_path:
            return []
        try:
            res = subprocess.run([self.emulator_path, "-list-avds"], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except Exception as err:
            log.warning("list_android_avds failed: %s", err)
        return []

    def launch_android_emulator(self, avd_name: str | None = None) -> dict[str, Any]:
        """Launch an Android emulator instance in the background."""
        if not self.emulator_path:
            return {"ok": False, "error": "Android emulator binary not found in SDK"}

        avds = self.list_android_avds()
        target_avd = avd_name or (avds[0] if avds else None)
        if not target_avd:
            return {
                "ok": False,
                "error": "No Android Virtual Devices (AVD) configured yet. Open Android Studio to create one.",
                "action": "open_android_studio",
            }
        if target_avd.startswith("-"):
            return {"ok": False, "error": "Invalid AVD name"}

        try:
            cmd = [self.emulator_path, "-avd", target_avd, "-netdelay", "none", "-netspeed", "full"]
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {
                "ok": True,
                "action": "launch_emulator",
                "platform": "Android",
                "avd": target_avd,
                "message": f"Launching Android emulator '{target_avd}' in background. ADB will bind automatically.",
            }
        except Exception as err:
            return {"ok": False, "error": f"Failed to launch emulator: {err}"}

    def connect_android_device(self, address: str) -> dict[str, Any]:
        """Connect to Android device over TCP/IP (ADB Wi-Fi)."""
        if not self.adb_path:
            return {"ok": False, "error": "ADB binary not found"}

        clean_addr = address.strip()
        if not clean_addr or clean_addr.startswith("-") or any(c.isspace() for c in clean_addr):
            return {"ok": False, "error": "Invalid device IP/address"}

        if ":" not in clean_addr:
            clean_addr = f"{clean_addr}:5555"

        try:
            res = subprocess.run([self.adb_path, "connect", clean_addr], capture_output=True, text=True, timeout=8)
            out = res.stdout.strip()
            err_out = res.stderr.strip()
            success = (
                res.returncode == 0
                and "connected" in out.lower()
                and "cannot" not in out.lower()
                and "failed" not in out.lower()
            )
            resp: dict[str, Any] = {"ok": success, "address": clean_addr, "output": out}
            if not success:
                resp["error"] = out or err_out or f"Failed to connect to {clean_addr}"
            return resp
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def open_android_studio(self) -> dict[str, Any]:
        """Launch Android Studio application."""
        try:
            res = subprocess.run(["open", "-a", "Android Studio"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "action": "open_app", "app": "Android Studio"}
            return {"ok": False, "error": res.stderr.strip() or "Android Studio is not installed"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def list_ios_simulators(self) -> list[dict[str, Any]]:
        """List configured iOS Simulators if xcrun simctl or Xcode is installed."""
        now = time.monotonic()
        if self._simulators_cache and (now - self._simulators_cache[0]) < 10.0:
            return list(self._simulators_cache[1])

        sims: list[dict[str, Any]] = []
        cmd = self._simctl_cmd("list", "devices", "available")
        if cmd:
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
                if res.returncode == 0:
                    for line in res.stdout.splitlines():
                        m = re.search(r"^\s*([A-Za-z0-9\s\-().]+?)\s+\(([A-F0-9\-]+)\)\s+\((Booted|Shutdown)\)", line)
                        if m:
                            sims.append({
                                "name": m.group(1).strip(),
                                "udid": m.group(2).strip(),
                                "state": m.group(3).strip(),
                            })
            except Exception:
                pass
        self._simulators_cache = (now, sims)
        return list(sims)

    def launch_ios_simulator(self, simulator_name: str | None = None) -> dict[str, Any]:
        """Boot or open iOS Simulator."""
        if simulator_name:
            cmd = self._simctl_cmd("boot", simulator_name)
            if cmd:
                try:
                    boot_res = subprocess.run(cmd, capture_output=True, text=True, timeout=6)
                    if boot_res.returncode != 0 and "booted" not in boot_res.stderr.lower():
                        return {"ok": False, "error": boot_res.stderr.strip() or f"Failed to boot {simulator_name}"}
                except Exception as err:
                    return {"ok": False, "error": str(err)}

        try:
            res = subprocess.run(["open", "-a", "Simulator"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {
                    "ok": True,
                    "action": "launch_simulator",
                    "platform": "iOS",
                    "name": simulator_name or "Default Simulator",
                }
        except Exception as err:
            return {"ok": False, "error": str(err)}

        return {
            "ok": False,
            "error": "Xcode / iOS Simulator not detected on this Mac. Install Xcode from the Mac App Store to launch iOS Simulators, or automate your real iPhone via Apple Shortcuts.",
            "suggestion": "use_shortcuts",
        }

    def open_shortcuts_app(self) -> dict[str, Any]:
        """Launch native macOS/iOS Shortcuts app."""
        try:
            res = subprocess.run(["open", "-a", "Shortcuts"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "action": "open_app", "app": "Shortcuts"}
            return {"ok": False, "error": res.stderr.strip() or "Failed to open Shortcuts"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    # =========================================================================
    # Unified Mobile Tool Dispatcher
    # =========================================================================

    def execute_mobile_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute unified mobile automation commands."""
        t = tool.lower()
        target = arguments.get("device_id")

        if t in ("devices", "list_devices"):
            return {
                "ok": True,
                "android": self.list_android_devices(),
                "available_avds": self.list_android_avds(),
                "ios": self.list_ios_devices(),
                "available_ios_simulators": self.list_ios_simulators(),
            }
        elif t in ("android_tap", "tap"):
            return self.android_tap(arguments.get("x", 540), arguments.get("y", 1200), target)
        elif t in ("android_swipe", "swipe"):
            return self.android_swipe(
                arguments.get("x1", 540),
                arguments.get("y1", 1800),
                arguments.get("x2", 540),
                arguments.get("y2", 600),
                arguments.get("duration", 300),
                target,
            )
        elif t in ("android_type", "type"):
            return self.android_type_text(str(arguments.get("text", "")), target)
        elif t in ("android_key", "keyevent", "press_key"):
            return self.android_press_key(arguments.get("key", "home"), target)
        elif t in ("android_open", "open_app"):
            return self.android_open_app(str(arguments.get("app") or arguments.get("url") or "browser"), target)
        elif t in ("android_screenshot", "screenshot"):
            data = self.android_screenshot(target)
            if data:
                b64 = base64.b64encode(data).decode()
                return {"ok": True, "image_base64": f"data:image/png;base64,{b64}", "bytes": len(data)}
            return {"ok": False, "error": "Failed to capture Android screen"}
        elif t in ("ios_shortcut", "run_shortcut"):
            return self.run_ios_shortcut(str(arguments.get("shortcut", "")), str(arguments.get("input", "")))
        elif t in ("launch_emulator", "start_emulator", "android_emulator"):
            platform = str(arguments.get("platform", "android")).lower()
            name = arguments.get("name") or arguments.get("avd")
            if "ios" in platform:
                return self.launch_ios_simulator(name)
            return self.launch_android_emulator(name)
        elif t in ("connect_device", "connect_wifi", "adb_connect"):
            addr = str(arguments.get("address") or arguments.get("ip") or "")
            return self.connect_android_device(addr)
        elif t in ("open_android_studio",):
            return self.open_android_studio()
        elif t in ("open_shortcuts",):
            return self.open_shortcuts_app()
        else:
            return {"ok": False, "error": f"Unknown mobile tool: {tool}"}


mobile_automation = MobileAutomationEngine()
