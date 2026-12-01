"""OS1 Kiri Container Engine Integration.

Provides direct management of Kiri (https://github.com/libracoder/kiri) —
the lightweight Rust container runtime replacement for Docker Desktop.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("os1.kiri_automation")


class KiriAutomationEngine:
    """Manager for Kiri container runtime."""

    def __init__(self) -> None:
        self.kiri_path = self._locate_kiri()
        self.docker_path = self._locate_docker()
        self.socket_path = Path(os.path.expanduser("~/.kiri/run/docker.sock"))
        self.app_path = Path.home() / "Applications/Kiri.app"
        if not self.app_path.exists():
            self.app_path = Path("/Applications/Kiri.app")
        self._image_cache: dict[str, tuple[float, bool]] = {}

    def _locate_kiri(self) -> str | None:
        candidates = [
            os.path.expanduser("~/.kiri/bin/kiri"),
            shutil.which("kiri"),
            "/usr/local/bin/kiri",
            "/opt/homebrew/bin/kiri",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    def _locate_docker(self) -> str | None:
        candidates = [
            os.path.expanduser("~/.kiri/bin/docker"),
            shutil.which("docker"),
            "/usr/local/bin/docker",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    def get_status(self) -> dict[str, Any]:
        """Check status of Kiri runtime and daemon."""
        if not self.kiri_path:
            self.kiri_path = self._locate_kiri()
        if not self.docker_path:
            self.docker_path = self._locate_docker()

        installed = self.kiri_path is not None
        running = False
        version = ""
        engine_version = ""
        containers: list[dict[str, Any]] = []
        error_msg = ""

        if installed and self.kiri_path:
            try:
                res = subprocess.run([self.kiri_path, "version"], capture_output=True, text=True, timeout=3)
                if res.returncode == 0:
                    running = True
                    section = ""
                    for line in res.stdout.splitlines():
                        stripped = line.strip()
                        if stripped.startswith("Kiri:"):
                            section = "kiri"
                        elif stripped.startswith("Engine:"):
                            section = "engine"
                        elif stripped.startswith("Client:"):
                            section = "client"
                        elif stripped.startswith("Version:"):
                            val = stripped.split(":", 1)[1].strip()
                            if section == "kiri":
                                version = val
                            elif section == "engine":
                                engine_version = val
                            elif not version:
                                version = val
                else:
                    error_msg = res.stderr.strip() or res.stdout.strip()
            except Exception as err:
                log.warning("Kiri version check failed: %s", err)
                error_msg = str(err)

            if running:
                containers = self.list_containers()

        out: dict[str, Any] = {
            "ok": True,
            "installed": installed,
            "running": running,
            "version": version or ("unknown" if running else ""),
            "engine_version": engine_version,
            "engine": "Rust Container Engine (Lightweight MicroVM)",
            "kiri_path": self.kiri_path,
            "docker_path": self.docker_path,
            "socket": str(self.socket_path),
            "socket_exists": self.socket_path.exists(),
            "containers_count": len(containers),
            "containers": containers,
            "app_installed": self.app_path.exists(),
        }
        if error_msg and not running:
            out["diagnostic"] = error_msg
        return out

    def has_image(self, image_name: str) -> bool:
        """Check whether an OCI image is already cached locally in Kiri."""
        if not self.kiri_path or not image_name:
            return False
        now = time.monotonic()
        cached = self._image_cache.get(image_name)
        if cached and (now - cached[0]) < 30.0:
            return cached[1]
        present = False
        try:
            res = subprocess.run(
                [self.kiri_path, "images", "-q", image_name],
                capture_output=True,
                text=True,
                timeout=3,
            )
            present = res.returncode == 0 and bool(res.stdout.strip())
        except Exception:
            present = False
        self._image_cache[image_name] = (now, present)
        return present

    def list_containers(self, all_containers: bool = True) -> list[dict[str, Any]]:
        """List running and stopped containers managed by Kiri."""
        if not self.kiri_path:
            return []

        cmd = [self.kiri_path, "ps"]
        if all_containers:
            cmd.append("-a")
        cmd.extend(["--format", "{{json .}}"])

        containers = []
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                for line in res.stdout.strip().splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        c_data = json.loads(line)
                        containers.append({
                            "id": c_data.get("ID", ""),
                            "name": c_data.get("Names", ""),
                            "image": c_data.get("Image", ""),
                            "status": c_data.get("Status", ""),
                            "state": c_data.get("State", "running"),
                            "ports": c_data.get("Ports", ""),
                            "created": c_data.get("CreatedAt", ""),
                        })
                    except Exception:
                        pass
        except Exception as err:
            log.warning("list_containers failed: %s", err)
        return containers

    def run_container(
        self,
        image: str,
        name: str = "",
        command: str = "",
        ports: str = "",
        env_vars: dict[str, str] | None = None,
        detach: bool = True,
    ) -> dict[str, Any]:
        """Run a container using Kiri."""
        if not self.kiri_path:
            return {"ok": False, "error": "Kiri is not installed"}

        clean_img = image.strip()
        if not clean_img or clean_img.startswith("-") or "\n" in clean_img:
            return {"ok": False, "error": "Invalid container image name"}

        cmd = [self.kiri_path, "run"]
        if detach:
            cmd.append("-d")
        else:
            cmd.append("--rm")

        clean_name = name.strip()
        if clean_name:
            if clean_name.startswith("-") or "\n" in clean_name:
                return {"ok": False, "error": "Invalid container name"}
            cmd.extend(["--name", clean_name])

        clean_ports = ports.strip()
        if clean_ports:
            if clean_ports.startswith("-") or "\n" in clean_ports:
                return {"ok": False, "error": "Invalid port mapping"}
            cmd.extend(["-p", clean_ports])

        if env_vars:
            for k, v in env_vars.items():
                cmd.extend(["-e", f"{k}={v}"])

        cmd.append(clean_img)
        if command.strip():
            try:
                cmd.extend(shlex.split(command.strip()))
            except ValueError:
                cmd.extend(command.strip().split())

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
                cid = lines[-1] if lines else ""
                return {"ok": True, "action": "run", "container_id": cid[:12], "output": res.stdout.strip()}
            return {"ok": False, "error": res.stderr.strip() or res.stdout.strip() or "Failed to run container"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Kiri container start timed out after 30s"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def stop_container(self, container_id: str) -> dict[str, Any]:
        """Stop a running container."""
        if not self.kiri_path:
            return {"ok": False, "error": "Kiri is not installed"}
        cid = container_id.strip()
        if not cid or cid.startswith("-"):
            return {"ok": False, "error": "Invalid container ID"}

        try:
            res = subprocess.run([self.kiri_path, "stop", cid], capture_output=True, text=True, timeout=10)
            out: dict[str, Any] = {"ok": res.returncode == 0, "container_id": cid, "output": res.stdout.strip()}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or f"Failed to stop container {cid}"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def remove_container(self, container_id: str) -> dict[str, Any]:
        """Force-remove a container."""
        if not self.kiri_path:
            return {"ok": False, "error": "Kiri is not installed"}
        cid = container_id.strip()
        if not cid or cid.startswith("-"):
            return {"ok": False, "error": "Invalid container ID"}

        try:
            res = subprocess.run([self.kiri_path, "rm", "-f", cid], capture_output=True, text=True, timeout=10)
            out: dict[str, Any] = {"ok": res.returncode == 0, "container_id": cid, "output": res.stdout.strip()}
            if res.returncode != 0:
                out["error"] = res.stderr.strip() or f"Failed to remove container {cid}"
            return out
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def get_container_logs(self, container_id: str, tail: int = 40) -> str:
        """Fetch latest stdout/stderr logs from a container."""
        if not self.kiri_path:
            return "Kiri not installed"
        cid = container_id.strip()
        if not cid or cid.startswith("-"):
            return "Invalid container ID"
        safe_tail = max(1, min(1000, int(tail)))

        try:
            res = subprocess.run(
                [self.kiri_path, "logs", "--tail", str(safe_tail), cid],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode != 0:
                return f"Error reading logs: {res.stderr.strip() or 'command failed'}"
            return res.stdout.strip() or res.stderr.strip() or "No output logged yet."
        except Exception as err:
            return f"Error reading logs: {err}"

    def open_kiri_gui(self) -> dict[str, Any]:
        """Open Kiri native desktop application."""
        target = str(self.app_path) if self.app_path.exists() else "Kiri"
        try:
            res = subprocess.run(["open", "-a", target], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "action": "open_app", "app": "Kiri"}
            return {"ok": False, "error": res.stderr.strip() or "Kiri.app not found"}
        except Exception as err:
            return {"ok": False, "error": str(err)}

    def execute_kiri_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatcher for Kiri container tools."""
        t = tool.lower()
        if t in ("status", "info"):
            return self.get_status()
        elif t in ("list", "ps", "containers"):
            return {"ok": True, "containers": self.list_containers(bool(arguments.get("all", True)))}
        elif t in ("run", "start"):
            return self.run_container(
                image=str(arguments.get("image", "alpine")),
                name=str(arguments.get("name", "")),
                command=str(arguments.get("command", "")),
                ports=str(arguments.get("ports", "")),
                detach=bool(arguments.get("detach", True)),
            )
        elif t in ("stop",):
            return self.stop_container(str(arguments.get("id") or arguments.get("container_id", "")))
        elif t in ("rm", "delete", "remove"):
            return self.remove_container(str(arguments.get("id") or arguments.get("container_id", "")))
        elif t in ("logs",):
            if not self.kiri_path:
                return {"ok": False, "error": "Kiri is not installed"}
            cid = str(arguments.get("id") or arguments.get("container_id", "")).strip()
            if not cid or cid.startswith("-"):
                return {"ok": False, "error": "Container ID is required"}
            try:
                tail = max(1, min(1000, int(arguments.get("tail", 40))))
            except (TypeError, ValueError):
                tail = 40
            res = subprocess.run(
                [self.kiri_path, "logs", "--tail", str(tail), cid],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode != 0:
                return {"ok": False, "error": res.stderr.strip() or f"Failed to read logs for {cid}"}
            return {"ok": True, "logs": res.stdout.strip() or res.stderr.strip() or "No output logged yet."}
        elif t in ("open_app", "ui"):
            return self.open_kiri_gui()
        else:
            return {"ok": False, "error": f"Unknown Kiri tool: {tool}"}


kiri_automation = KiriAutomationEngine()
