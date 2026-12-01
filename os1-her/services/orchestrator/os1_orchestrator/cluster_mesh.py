"""Mave Cluster Mesh, LAN Discovery & Device-Adaptive Model Scaling.

Core Invariants:
1. Mobile-First Primary Brain: Every node (phone, tablet, laptop) boots on an ultra-compact
   4-bit model (`Qwen2.5-1.5B-Instruct-4bit` ~0.95 GB, or `Qwen2.5-0.5B` on <=4 GB RAM phones).
2. Device-Adaptive Escalation: When a complex task arrives, inspects real host RAM & free
   disk via `DeviceProfiler` to install/load larger local models (3B/14B), offload to a beefier
   node in the Family Ecosystem cluster, or route to a frontier API.
3. Live LAN Ecosystem Discovery & Secure PIN Pairing: Broadcasts and listens on UDP port 45871,
   uses CSPRNG 6-digit pairing PINs with brute-force lockout, and revokes bearer tokens on unpair.
"""

from __future__ import annotations

import json
import logging
import math
import os
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from .local_brain_runtime import (
    LAPTOP_ESCALATED_MODEL,
    MOBILE_PRIMARY_MODEL,
    MOBILE_ULTRA_LIGHT_MODEL,
    WORKSTATION_HEAVY_MODEL,
    DeviceProfiler,
    LocalBrainRuntime,
)

log = logging.getLogger("os1.cluster_mesh")

DISCOVERY_PORT = 45871
MAX_PIN_ATTEMPTS = 5


class ModelTier(str, Enum):
    MICRO = "micro"  # Qwen 2.5 0.5B (<=4GB phones)
    DEFAULT_LOCAL = "default_local"  # Mobile-first primary: Qwen 2.5 1.5B-4bit (~0.95 GB)
    ESCALATED_3B = "escalated_3b"  # Qwen 2.5 3B-4bit (~1.9 GB, >=8GB RAM)
    HIGH_LOCAL = "high_local"  # Qwen 2.5 14B-4bit (~8.5 GB, >=16GB RAM)
    CLUSTER_DISTRIBUTED = "cluster_distributed"  # Pooled across 2+ nodes (exo / llama.cpp RPC)
    FRONTIER_API = "frontier_api"  # External API fallback when local hardware is maxed


@dataclass
class ClusterNode:
    device_id: str
    name: str
    device_type: str  # "mac", "mobile", "server", "iot"
    ram_gb: float
    free_disk_gb: float = 4.0
    has_metal_or_cuda: bool = False
    status: str = "online"  # "online", "idle", "busy", "offline"
    capabilities: list[str] = field(default_factory=list)
    endpoint_url: Optional[str] = None
    last_seen: float = field(default_factory=time.time)


@dataclass
class ModelEscalationOrder:
    current_tier: ModelTier
    target_tier: ModelTier
    recommended_model: str
    download_required: bool
    download_size_gb: float
    fits_on_host: bool
    reason: str
    target_device: str
    install_key: str = "primary"


@dataclass
class FamilyEcosystemPlan:
    ecosystem_name: str
    admin_device_id: str
    nodes: dict[str, ClusterNode] = field(default_factory=dict)
    shared_memory_allowed: bool = True
    cluster_compute_enabled: bool = True


class ClusterMesh:
    """Manages real host hardware profiling, LAN peer discovery, and dynamic LLM scaling."""

    MODEL_SPECS = {
        ModelTier.MICRO: {
            "name": MOBILE_ULTRA_LIGHT_MODEL,
            "size_gb": 0.45,
            "min_ram_gb": 2.0,
            "install_key": "micro",
            "description": "Ultra-compact mobile brain for <=4 GB devices.",
        },
        ModelTier.DEFAULT_LOCAL: {
            "name": MOBILE_PRIMARY_MODEL,
            "size_gb": 0.95,
            "min_ram_gb": 4.0,
            "install_key": "primary",
            "description": "Mobile-first primary brain (runs on smartphones & laptops).",
        },
        ModelTier.ESCALATED_3B: {
            "name": LAPTOP_ESCALATED_MODEL,
            "size_gb": 2.1,
            "min_ram_gb": 8.0,
            "install_key": "escalated_3b",
            "description": "Mid-tier local upgrade for deeper planning on >=8 GB devices.",
        },
        ModelTier.HIGH_LOCAL: {
            "name": WORKSTATION_HEAVY_MODEL,
            "size_gb": 8.8,
            "min_ram_gb": 16.0,
            "install_key": "heavy_14b",
            "description": "High-capacity workstation local brain (>=16 GB RAM).",
        },
        ModelTier.CLUSTER_DISTRIBUTED: {
            "name": "Qwen/Qwen2.5-32B-Instruct-GGUF (Sharded)",
            "size_gb": 19.5,
            "min_ram_gb": 32.0,
            "install_key": "cluster_32b",
            "description": "Sharded across local family cluster nodes via RPC/exo.",
        },
        ModelTier.FRONTIER_API: {
            "name": "claude-sonnet-4-6",
            "size_gb": 0.0,
            "min_ram_gb": 0.0,
            "install_key": "api",
            "description": "Cloud API escalation when local RAM/disk cannot fit larger weights.",
        },
    }

    def __init__(
        self,
        primary_device_name: str | None = None,
        runtime: LocalBrainRuntime | None = None,
    ) -> None:
        self.runtime = runtime or LocalBrainRuntime()
        self.host_profile = self.runtime.profile
        self.ecosystem = FamilyEcosystemPlan(
            ecosystem_name="Mave Household Ecosystem",
            admin_device_id="node_primary_host",
        )
        host_name = primary_device_name or f"{socket.gethostname()} ({self.host_profile.cpu_brand})"
        self.register_node(
            ClusterNode(
                device_id="node_primary_host",
                name=host_name,
                device_type="mac" if self.host_profile.os_name == "macOS" else self.host_profile.os_name.lower(),
                ram_gb=self.host_profile.total_ram_gb,
                free_disk_gb=self.host_profile.free_disk_gb,
                has_metal_or_cuda=self.host_profile.has_metal,
                capabilities=[
                    "orchestrator",
                    "cosyvoice2_tts",
                    "whisper_asr",
                    "keyboard_companion",
                    "apple_vision" if self.host_profile.os_name == "macOS" else "vision",
                ],
                endpoint_url=os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:9000"),
            )
        )
        self.current_tier = (
            ModelTier.MICRO if self.host_profile.total_ram_gb <= 4.5 else ModelTier.DEFAULT_LOCAL
        )
        self._discovery_running = False
        self._discovery_thread: Optional[threading.Thread] = None
        self._pending_pins: dict[str, dict[str, Any]] = {}
        self._failed_pin_attempts: int = 0
        self._paired_tokens: dict[str, str] = {}
        self._last_profile_refresh: float = time.monotonic()

    @staticmethod
    def get_local_ip() -> str:
        """Discover the machine's primary local LAN IP address."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                return s.getsockname()[0]
        except Exception:
            return "127.0.0.1"

    def generate_pairing_pin(self, expires_seconds: int = 900) -> dict[str, Any]:
        """Generate a cryptographic 6-digit PIN and local URL for instant cross-device pairing."""
        now = time.time()
        self._pending_pins = {k: v for k, v in self._pending_pins.items() if v["expires_at"] > now}
        self._failed_pin_attempts = 0

        pin = f"{secrets.randbelow(900000) + 100000}"
        local_ip = self.get_local_ip()
        pair_url = f"http://{local_ip}:9000?pair={pin}"
        ttl = max(60, min(3600, int(expires_seconds)))
        entry = {
            "pin": pin,
            "created_at": now,
            "expires_at": now + ttl,
            "local_ip": local_ip,
            "pair_url": pair_url,
        }
        self._pending_pins[pin] = entry
        log.info("Generated new cluster pairing PIN (valid for %ds)", ttl)
        return {
            "ok": True,
            "pin": pin,
            "expires_in_seconds": ttl,
            "local_ip": local_ip,
            "pair_url": pair_url,
        }

    def verify_pairing_pin(
        self,
        pin: str,
        name: str,
        device_type: str = "mobile",
        ram_gb: float = 4.0,
        capabilities: list[str] | None = None,
        endpoint_url: str | None = None,
    ) -> dict[str, Any]:
        """Verify an entered 6-digit PIN with brute-force lockout and admit the new device."""
        now = time.time()
        self._pending_pins = {k: v for k, v in self._pending_pins.items() if v["expires_at"] > now}
        clean_pin = pin.replace("-", "").strip()
        record = self._pending_pins.get(clean_pin)
        if not record:
            self._failed_pin_attempts += 1
            if self._failed_pin_attempts >= MAX_PIN_ATTEMPTS:
                self._pending_pins.clear()
                return {
                    "ok": False,
                    "error": "Too many invalid pairing attempts. Active pairing codes invalidated; please generate a new PIN.",
                }
            return {"ok": False, "error": "Invalid or expired pairing PIN. Please generate a new code."}

        self._failed_pin_attempts = 0
        device_id = f"node_{secrets.token_hex(4)}"
        caps = capabilities or ["voice_client", "keyboard_companion"]
        safe_ram = max(0.5, float(ram_gb)) if math.isfinite(float(ram_gb)) else 4.0
        node = ClusterNode(
            device_id=device_id,
            name=name.strip() or "Cluster Peer",
            device_type=device_type,
            ram_gb=safe_ram,
            free_disk_gb=8.0,
            has_metal_or_cuda=False,
            status="online",
            capabilities=caps,
            endpoint_url=endpoint_url,
            last_seen=now,
        )
        self.register_node(node)
        token = f"mvt_{secrets.token_urlsafe(24)}"
        self._paired_tokens[token] = device_id
        self._pending_pins.pop(clean_pin, None)

        return {
            "ok": True,
            "device_id": device_id,
            "token": token,
            "ecosystem_name": self.ecosystem.ecosystem_name,
            "cluster_nodes_count": len(self.ecosystem.nodes),
            "total_ram_gb": self.get_cluster_total_ram_gb(),
            "active_model": self.runtime.active_model,
        }

    def unpair_node(self, device_id: str) -> bool:
        """Remove a device from the family cluster and revoke its pairing tokens."""
        if device_id in self.ecosystem.nodes and device_id != "node_primary_host":
            del self.ecosystem.nodes[device_id]
            self._paired_tokens = {tok: did for tok, did in self._paired_tokens.items() if did != device_id}
            return True
        return False

    def refresh_host_profile(self, force: bool = False) -> None:
        """Re-probe real RAM & free disk space on the host (cached 5s unless forced)."""
        now_m = time.monotonic()
        if not force and (now_m - self._last_profile_refresh) < 5.0:
            return
        self._last_profile_refresh = now_m
        self.host_profile = DeviceProfiler.probe(self.runtime.models_dir)
        primary = self.ecosystem.nodes.get("node_primary_host")
        if primary:
            primary.ram_gb = self.host_profile.total_ram_gb
            primary.free_disk_gb = self.host_profile.free_disk_gb
            primary.last_seen = time.time()

    def register_node(self, node: ClusterNode) -> None:
        """Register or refresh a device in the family cluster."""
        node.last_seen = time.time()
        self.ecosystem.nodes[node.device_id] = node
        log.info(
            "Registered cluster node: %s (%s, %.1f GB RAM, %.1f GB free)",
            node.name,
            node.device_type,
            node.ram_gb,
            node.free_disk_gb,
        )

    def get_cluster_total_ram_gb(self) -> float:
        """Calculate pooled memory across online devices."""
        return round(sum(n.ram_gb for n in self.ecosystem.nodes.values() if n.status == "online"), 2)

    def find_strongest_peer(self, min_ram_gb: float = 12.0) -> Optional[ClusterNode]:
        """Return an online remote peer with an endpoint and >= min_ram_gb."""
        candidates = [
            n
            for n in self.ecosystem.nodes.values()
            if n.device_id != "node_primary_host"
            and n.status == "online"
            and n.endpoint_url
            and n.ram_gb >= min_ram_gb
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda n: n.ram_gb)

    def start_lan_discovery(self, listen_port: int = DISCOVERY_PORT) -> None:
        """Start lightweight UDP LAN beacon listener for peer auto-discovery."""
        if self._discovery_running:
            return
        self._discovery_running = True

        def _listener() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind(("", listen_port))
                    sock.settimeout(1.5)
                except OSError as err:
                    log.debug("LAN discovery bind skipped on %d: %s", listen_port, err)
                    self._discovery_running = False
                    return

                while self._discovery_running:
                    try:
                        data, addr = sock.recvfrom(2048)
                        msg = json.loads(data.decode("utf-8"))
                        if not isinstance(msg, dict):
                            continue
                        dev_id = str(msg.get("device_id") or "").strip()
                        if msg.get("service") != "mave_cluster" or not dev_id or dev_id == "node_primary_host":
                            continue

                        ram = float(msg.get("ram_gb", 8.0))
                        disk = float(msg.get("free_disk_gb", 4.0))
                        if not (math.isfinite(ram) and 0.5 <= ram <= 2048.0):
                            ram = 8.0
                        if not (math.isfinite(disk) and 0.0 <= disk <= 100000.0):
                            disk = 4.0

                        # Bind peer endpoint strictly to observed UDP sender IP (prevents spoofed SSRF URLs)
                        raw_url = str(msg.get("endpoint_url") or "")
                        parsed = urlparse(raw_url) if raw_url else None
                        port = parsed.port if (parsed and parsed.port and 1 <= parsed.port <= 65535) else 9000
                        safe_endpoint = f"http://{addr[0]}:{port}"

                        caps = msg.get("capabilities")
                        safe_caps = [str(c) for c in caps[:12]] if isinstance(caps, list) else []

                        self.register_node(
                            ClusterNode(
                                device_id=dev_id[:64],
                                name=str(msg.get("name") or addr[0])[:64],
                                device_type=str(msg.get("device_type") or "peer")[:24],
                                ram_gb=ram,
                                free_disk_gb=disk,
                                has_metal_or_cuda=bool(msg.get("has_gpu", False)),
                                capabilities=safe_caps,
                                endpoint_url=safe_endpoint,
                            )
                        )
                    except socket.timeout:
                        continue
                    except Exception:
                        continue

        self._discovery_thread = threading.Thread(target=_listener, daemon=True, name="mave-lan-discovery")
        self._discovery_thread.start()

    def stop_lan_discovery(self) -> None:
        self._discovery_running = False

    def broadcast_presence(self, port: int = DISCOVERY_PORT) -> bool:
        """Send one UDP broadcast packet announcing this node to the LAN family cluster."""
        payload = json.dumps(
            {
                "service": "mave_cluster",
                "device_id": socket.gethostname(),
                "name": socket.gethostname(),
                "device_type": "mac" if self.host_profile.os_name == "macOS" else self.host_profile.os_name.lower(),
                "ram_gb": self.host_profile.total_ram_gb,
                "free_disk_gb": self.host_profile.free_disk_gb,
                "has_gpu": self.host_profile.has_metal,
                "endpoint_url": os.environ.get("ORCHESTRATOR_URL", "http://127.0.0.1:9000"),
            }
        ).encode("utf-8")
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(payload, ("255.255.255.255", port))
            return True
        except Exception:
            return False

    def evaluate_model_escalation(
        self,
        task_description: str,
        user_preference: str = "auto",
    ) -> ModelEscalationOrder:
        """Select mobile-first primary brain or escalate based on real RAM, disk, and cluster peers."""
        self.refresh_host_profile()
        lower = task_description.lower()
        total_ram = self.get_cluster_total_ram_gb()
        online_nodes = [n for n in self.ecosystem.nodes.values() if n.status == "online"]
        has_cluster = len(online_nodes) > 1
        host_ram = self.host_profile.total_ram_gb
        free_disk = self.host_profile.free_disk_gb

        is_complex = user_preference == "heavy" or any(
            w in lower
            for w in (
                "deep reasoning",
                "hard math",
                "huge refactor",
                "highest quality model",
                "think deeply",
                "complex architecture",
                "research report",
            )
        )

        if not is_complex:
            target = ModelTier.MICRO if host_ram <= 4.5 else ModelTier.DEFAULT_LOCAL
            spec = self.MODEL_SPECS[target]
            installed = self.runtime.is_model_cached_locally(spec["name"])
            return ModelEscalationOrder(
                current_tier=self.current_tier,
                target_tier=target,
                recommended_model=spec["name"],
                download_required=not installed,
                download_size_gb=0.0 if installed else spec["size_gb"],
                fits_on_host=free_disk >= spec["size_gb"] + 0.5,
                reason="Mobile-first primary brain handles everyday voice, memory, and device control.",
                target_device="node_primary_host",
                install_key=spec["install_key"],
            )

        peer = self.find_strongest_peer(min_ram_gb=16.0)
        if total_ram >= 32.0 and has_cluster:
            target = ModelTier.CLUSTER_DISTRIBUTED
            target_dev = "cluster_mesh"
        elif host_ram >= 16.0 and free_disk >= 9.5:
            target = ModelTier.HIGH_LOCAL
            target_dev = "node_primary_host"
        elif peer is not None:
            target = ModelTier.HIGH_LOCAL
            target_dev = peer.device_id
        elif host_ram >= 7.5 and free_disk >= 2.8:
            target = ModelTier.ESCALATED_3B
            target_dev = "node_primary_host"
        else:
            target = ModelTier.FRONTIER_API
            target_dev = "cloud_api"

        spec = self.MODEL_SPECS[target]
        installed = target == ModelTier.FRONTIER_API or self.runtime.is_model_cached_locally(spec["name"])
        return ModelEscalationOrder(
            current_tier=self.current_tier,
            target_tier=target,
            recommended_model=spec["name"],
            download_required=(not installed) and target != ModelTier.FRONTIER_API,
            download_size_gb=0.0 if installed else spec["size_gb"],
            fits_on_host=free_disk >= spec["size_gb"] + 0.8,
            reason=(
                f"Complex task escalated to {spec['name']} "
                f"(Host RAM {host_ram} GB, free disk {free_disk} GB)."
            ),
            target_device=target_dev,
            install_key=spec["install_key"],
        )

    def install_for_task(self, task_description: str) -> dict[str, Any]:
        """Order model installation for the current device when task complexity requires it."""
        order = self.evaluate_model_escalation(task_description, user_preference="heavy")
        if order.target_tier == ModelTier.FRONTIER_API:
            return {
                "ok": False,
                "order": order.__dict__,
                "reason": "Host RAM/disk insufficient for heavy local weights; route to peer or cloud API.",
            }
        res = self.runtime.install_model_for_device(order.install_key)
        if res.get("ok"):
            self.current_tier = order.target_tier
        return {"order": order.__dict__, "install_result": res}

    async def delegate_to_peer(self, node: ClusterNode, endpoint: str, payload: dict[str, Any], token: str = "") -> dict[str, Any]:
        """Delegate inference or background work to a connected device in the family cluster."""
        if not node.endpoint_url:
            return {"ok": False, "error": "Peer has no endpoint_url"}
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        url = f"{node.endpoint_url.rstrip('/')}{endpoint}"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                try:
                    data = resp.json()
                except Exception:
                    data = {"raw": resp.text[:400]}
                return {"ok": resp.is_success, "status": resp.status_code, "data": data}
        except Exception as err:
            return {"ok": False, "error": str(err)}
