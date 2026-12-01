"""Mobile-First Local Brain Runtime & Device-Adaptive Model Scaler.

Primary Brain:
- Mobile-capable 4-bit model (`Qwen2.5-1.5B-Instruct-4bit`, ~950 MB; or `Qwen2.5-0.5B-Instruct-4bit`
  on <=4 GB RAM phones) that runs natively on iOS, Android, and Apple Silicon laptops.
- Escalation: When a task exceeds the primary brain's reasoning depth, inspects actual device
  hardware (RAM, free disk, Metal/CUDA) and installs or routes to larger local models (3B/7B/14B)
  or cluster peers/APIs.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .inference_optimizer import InferenceOptimizer, OptimizationPlan

log = logging.getLogger("os1.local_brain")

MOBILE_ULTRA_LIGHT_MODEL = "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
MOBILE_PRIMARY_MODEL = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
LAPTOP_ESCALATED_MODEL = "mlx-community/Qwen2.5-3B-Instruct-4bit"
WORKSTATION_HEAVY_MODEL = "mlx-community/Qwen2.5-14B-Instruct-4bit"

OLLAMA_PRIMARY_MODEL = "qwen2.5:1.5b"
OLLAMA_ULTRA_LIGHT_MODEL = "qwen2.5:0.5b"
OLLAMA_ESCALATED_MODEL = "qwen2.5:3b"
OLLAMA_HEAVY_MODEL = "qwen2.5:14b"


@dataclass
class DeviceProfile:
    device_class: str  # "mobile_low", "mobile_flagship", "laptop_8gb", "workstation_16gb+"
    os_name: str
    arch: str
    cpu_brand: str
    total_ram_gb: float
    free_disk_gb: float
    has_metal: bool
    has_mlx: bool
    has_ollama: bool
    recommended_primary_model: str
    max_local_model_tier: str  # "0.5b", "1.5b", "3b", "14b", "32b"
    has_llama_server: bool = False


class DeviceProfiler:
    """Probes real host hardware specs (RAM, CPU, GPU, disk, runtimes)."""

    @staticmethod
    def _detect_ram_gb() -> float:
        try:
            if sys.platform == "darwin":
                out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2).strip()
                return round(int(out) / (1024**3), 2)
            if sys.platform.startswith("linux") and os.path.exists("/proc/meminfo"):
                with open("/proc/meminfo", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("MemTotal:"):
                            kb = int(line.split()[1])
                            return round(kb / (1024**2), 2)
            if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
                pages = os.sysconf("SC_PHYS_PAGES")
                page_size = os.sysconf("SC_PAGE_SIZE")
                return round((pages * page_size) / (1024**3), 2)
        except Exception as err:
            log.debug("RAM probe note: %s", err)
        return 8.0

    @staticmethod
    def _detect_cpu_brand() -> str:
        try:
            if sys.platform == "darwin":
                return subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2).strip()
        except Exception:
            pass
        return platform.processor() or platform.machine()

    @staticmethod
    def find_mlx_python() -> Optional[Path]:
        """Locate a Python interpreter that has `mlx_lm` installed (shared with asr_wispr_flow)."""
        candidates = [
            Path(sys.executable),
            Path(__file__).resolve().parents[4] / "asr_wispr_flow" / ".venv" / "bin" / "python",
            Path.home() / ".mave" / "venv" / "bin" / "python",
        ]
        for py in candidates:
            if py.exists() and os.access(py, os.X_OK):
                # Quick site-packages check avoids slow subprocess spawn
                site_pkgs = list(py.parent.parent.glob("lib/python*/site-packages/mlx_lm"))
                if site_pkgs:
                    return py
        return None

    @staticmethod
    def find_ollama() -> Optional[Path]:
        candidates = [
            shutil.which("ollama"),
            str(Path.home() / ".os1" / "bin" / "ollama"),
            str(Path.home() / ".mave" / "bin" / "ollama"),
            "/Applications/Ollama.app/Contents/Resources/ollama",
            "/usr/local/bin/ollama",
            "/opt/homebrew/bin/ollama",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return Path(c)
        return None

    @staticmethod
    def find_llama_server() -> Optional[Path]:
        candidates = [
            shutil.which("llama-server"),
            str(Path.home() / ".mave" / "bin" / "llama-server"),
            "/opt/homebrew/bin/llama-server",
            "/usr/local/bin/llama-server",
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return Path(c)
        return None

    @classmethod
    def probe(cls, storage_path: Path | None = None) -> DeviceProfile:
        ram_gb = cls._detect_ram_gb()
        arch = platform.machine()
        cpu_brand = cls._detect_cpu_brand()
        target = storage_path or Path.home()
        try:
            usage = shutil.disk_usage(str(target if target.exists() else Path.home()))
            free_disk_gb = round(usage.free / (1024**3), 2)
        except Exception:
            free_disk_gb = 4.0

        is_macos = sys.platform == "darwin"
        has_metal = is_macos and arch == "arm64"
        has_mlx = cls.find_mlx_python() is not None
        has_ollama = cls.find_ollama() is not None
        has_llama_server = cls.find_llama_server() is not None

        if "ANDROID_ROOT" in os.environ or "ANDROID_DATA" in os.environ:
            os_name = "Android"
        elif is_macos:
            os_name = "macOS"
        elif sys.platform == "win32":
            os_name = "Windows"
        else:
            os_name = "Linux"

        if ram_gb <= 4.5:
            device_class = "mobile_low"
            rec_primary = MOBILE_ULTRA_LIGHT_MODEL
            max_tier = "0.5b"
        elif ram_gb <= 7.0:
            device_class = "mobile_flagship"
            rec_primary = MOBILE_PRIMARY_MODEL
            max_tier = "1.5b"
        elif ram_gb <= 12.0:
            device_class = "laptop_8gb"
            rec_primary = MOBILE_PRIMARY_MODEL
            max_tier = "3b" if free_disk_gb >= 2.5 else "1.5b"
        else:
            device_class = "workstation_16gb+"
            rec_primary = MOBILE_PRIMARY_MODEL
            max_tier = "14b" if ram_gb >= 16.0 and free_disk_gb >= 10.0 else "3b"

        return DeviceProfile(
            device_class=device_class,
            os_name=os_name,
            arch=arch,
            cpu_brand=cpu_brand,
            total_ram_gb=ram_gb,
            free_disk_gb=free_disk_gb,
            has_metal=has_metal,
            has_mlx=has_mlx,
            has_ollama=has_ollama,
            recommended_primary_model=rec_primary,
            max_local_model_tier=max_tier,
            has_llama_server=has_llama_server,
        )


@dataclass
class InferenceResult:
    text: str
    backend: str  # "mlx_lm_server", "mlx_subprocess", "ollama", "openai_compat", "anthropic", "offline_fallback"
    model: str
    is_live_neural: bool
    latency_ms: float
    escalated: bool = False


class LocalBrainRuntime:
    """Real multi-backend inference + device-aware model installer for Mave's primary brain."""

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = models_dir or (Path.home() / ".mave" / "models" / "llm")
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.profile = DeviceProfiler.probe(self.models_dir)
        self.active_model: str = os.environ.get("MAVE_PRIMARY_MODEL", self.profile.recommended_primary_model)
        self.mlx_server_url = os.environ.get("MAVE_MLX_URL", "http://127.0.0.1:8080/v1")
        self.llama_server_url = os.environ.get("MAVE_LLAMA_URL", "http://127.0.0.1:8081/v1")
        self.qwen_endpoint_url = os.environ.get("QWEN_ENDPOINT_URL", "http://127.0.0.1:8000/v1")
        self._mlx_worker_proc: Optional[subprocess.Popen[str]] = None
        self._mlx_starting_model: Optional[str] = None
        self._mlx_started_at: float = 0.0
        self._llama_worker_proc: Optional[subprocess.Popen[str]] = None
        self.optimizer = InferenceOptimizer()
        self.active_plan: Optional[OptimizationPlan] = None
        self.is_bootstrapping: bool = False
        self.bootstrap_status: str = "idle"
        atexit.register(self.shutdown)

    def shutdown(self) -> None:
        """Terminate any managed local LLM worker subprocesses cleanly on exit."""
        for attr in ("_mlx_worker_proc", "_llama_worker_proc"):
            proc = getattr(self, attr, None)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            setattr(self, attr, None)

    def optimize_for_model(self, model_id: str | None = None, task: str = "chat") -> OptimizationPlan:
        """Compute hardware-aware optimization plan (KV quant, speculative draft, prefix cache)."""
        target = model_id or self.active_model
        return self.optimizer.plan(
            model=target,
            total_ram_gb=self.profile.total_ram_gb,
            has_metal=self.profile.has_metal,
            has_mlx=self.profile.has_mlx,
            has_llama_server=self.profile.has_llama_server,
            task=task,
            is_gguf=target.lower().endswith(".gguf"),
            cached_checker=self.is_model_cached_locally,
        )

    def resolve_local_model_path(self, repo_id: str) -> str:
        """Resolve local model directory if downloaded into ~/.mave/models/llm, else HF repo ID."""
        if os.path.isdir(repo_id):
            return repo_id
        sub_name = repo_id.replace("/", "__")
        for base in (self.models_dir, Path.home() / ".mave" / "models" / "llm"):
            local_sub = base / sub_name
            if local_sub.exists() and self._dir_has_weights(local_sub):
                return str(local_sub)
        return repo_id

    def is_mlx_server_alive(self) -> bool:
        """Check whether local MLX OpenAI server (:8080) is listening."""
        try:
            url = f"{self.mlx_server_url.rstrip('/')}/models"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                return resp.status == 200
        except Exception:
            return False

    def ensure_mlx_server_running(
        self,
        model_id: str | None = None,
        port: int = 8080,
        task: str = "chat",
    ) -> dict[str, Any]:
        """Start and connect `mlx_lm server` with hardware-tuned KV quant, prefix cache, and speculative drafting."""
        if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("MAVE_ALLOW_SERVER_SPAWN_IN_TEST") != "1":
            return {"ok": False, "reason": "skipped_in_test"}
        target = model_id or self.active_model
        if self.is_mlx_server_alive() and (model_id is None or target == self.active_model):
            return {"ok": True, "already_running": True, "url": self.mlx_server_url, "model": self.active_model}

        mlx_py = DeviceProfiler.find_mlx_python()
        if not mlx_py:
            return {"ok": False, "reason": "mlx_lm Python runtime not found"}
        if not self.is_model_cached_locally(target):
            return {"ok": False, "reason": f"Model '{target}' not yet cached locally"}

        model_arg = self.resolve_local_model_path(target)
        # Never terminate an already-booting mlx_lm worker for the same model while cold import finishes
        if (
            self._mlx_worker_proc
            and self._mlx_worker_proc.poll() is None
            and self._mlx_starting_model in {target, model_arg}
            and (time.monotonic() - self._mlx_started_at) < 120.0
        ):
            return {
                "ok": True,
                "starting": True,
                "pid": self._mlx_worker_proc.pid,
                "url": self.mlx_server_url,
                "model": self.active_model,
            }

        # Stop existing managed server if hot-swapping to an escalated model
        if self._mlx_worker_proc and self._mlx_worker_proc.poll() is None:
            self._mlx_worker_proc.terminate()
            try:
                self._mlx_worker_proc.wait(timeout=4.0)
            except Exception:
                self._mlx_worker_proc.kill()

        plan = self.optimize_for_model(target, task=task)
        draft_arg = self.resolve_local_model_path(plan.draft_model) if plan.draft_model else None
        cmd = self.optimizer.build_mlx_server_args(
            mlx_py,
            model_arg,
            plan,
            port=port,
            draft_model_arg=draft_arg,
        )
        self._mlx_worker_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._mlx_starting_model = model_arg
        self._mlx_started_at = time.monotonic()
        self.active_model = model_arg
        self.active_plan = plan
        self.mlx_server_url = f"http://127.0.0.1:{port}/v1"
        return {
            "ok": True,
            "pid": self._mlx_worker_proc.pid,
            "url": self.mlx_server_url,
            "model": model_arg,
            "optimization": plan.to_dict(),
        }

    def is_llama_server_alive(self) -> bool:
        """Check whether local `llama-server` (:8081) is listening."""
        try:
            url = f"{self.llama_server_url.rstrip('/')}/models"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                return resp.status == 200
        except Exception:
            return False

    def ensure_llama_server_running(
        self,
        model_path: str,
        port: int = 8081,
        task: str = "chat",
        draft_model_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Start single-binary `llama-server` (Metal/CUDA) with quantized KV & speculative drafting."""
        if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("MAVE_ALLOW_SERVER_SPAWN_IN_TEST") != "1":
            return {"ok": False, "reason": "skipped_in_test"}
        llama_bin = DeviceProfiler.find_llama_server()
        if not llama_bin:
            return {"ok": False, "reason": "llama-server binary not found"}
        if not os.path.exists(model_path):
            return {"ok": False, "reason": f"GGUF model not found at '{model_path}'"}

        if self._llama_worker_proc and self._llama_worker_proc.poll() is None:
            self._llama_worker_proc.terminate()
            try:
                self._llama_worker_proc.wait(timeout=4.0)
            except Exception:
                self._llama_worker_proc.kill()

        plan = self.optimize_for_model(model_path, task=task)
        cmd = self.optimizer.build_llama_server_args(
            llama_bin,
            model_path,
            plan,
            port=port,
            draft_model_path=draft_model_path,
        )
        self._llama_worker_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.active_plan = plan
        self.llama_server_url = f"http://127.0.0.1:{port}/v1"
        return {
            "ok": True,
            "pid": self._llama_worker_proc.pid,
            "url": self.llama_server_url,
            "model": model_path,
            "optimization": plan.to_dict(),
        }

    async def ensure_primary_brain_ready_async(
        self,
        progress_cb: Optional[Callable[[str, int], None]] = None,
    ) -> dict[str, Any]:
        """Self-bootstrap: select mobile-first primary model, download if missing, start server & bind."""
        if self.is_bootstrapping:
            return {"ok": True, "status": "already_bootstrapping"}
        self.is_bootstrapping = True
        self.bootstrap_status = "checking"

        try:
            self.profile = DeviceProfiler.probe(self.models_dir)
            # Pick 0.5B if RAM <= 4.5GB OR free disk < 1.8GB so it self-fits automatically
            tier = (
                "micro"
                if (self.profile.total_ram_gb <= 4.5 or self.profile.free_disk_gb < 1.8)
                else "primary"
            )
            target_repo = MOBILE_ULTRA_LIGHT_MODEL if tier == "micro" else MOBILE_PRIMARY_MODEL
            loop = asyncio.get_running_loop()

            if self.is_model_cached_locally(target_repo):
                self.active_model = self.resolve_local_model_path(target_repo)
                self.bootstrap_status = "connecting_server"
                res = await loop.run_in_executor(None, self.ensure_mlx_server_running, self.active_model)
                self.bootstrap_status = "ready"
                return {"ok": True, "tier": tier, "model": self.active_model, "server": res}

            if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("MAVE_ALLOW_DOWNLOAD_IN_TEST") != "1":
                self.bootstrap_status = "skipped_in_test"
                return {"ok": False, "tier": tier, "reason": "skipped_download_in_test"}

            # Download weights autonomously in background thread
            self.bootstrap_status = "downloading"
            res_dl = await loop.run_in_executor(None, self.install_model_for_device, tier, progress_cb)
            if res_dl.get("ok"):
                self.bootstrap_status = "starting_server"
                srv = await loop.run_in_executor(None, self.ensure_mlx_server_running, self.active_model)
                self.bootstrap_status = "ready"
                return {"ok": True, "tier": tier, "downloaded": True, "install": res_dl, "server": srv}

            self.bootstrap_status = f"fallback:{res_dl.get('reason', 'unavailable')}"
            return res_dl
        finally:
            self.is_bootstrapping = False

    async def auto_escalate_and_connect(self, task_description: str) -> dict[str, Any]:
        """Autonomously download and hot-connect a larger local model when task complexity demands."""
        self.profile = DeviceProfiler.probe(self.models_dir)
        tier = "heavy_14b" if (self.profile.total_ram_gb >= 16.0 and self.profile.free_disk_gb >= 9.6) else "escalated_3b"
        loop = asyncio.get_running_loop()
        res_dl = await loop.run_in_executor(None, self.install_model_for_device, tier, None)
        if res_dl.get("ok"):
            srv = await loop.run_in_executor(None, self.ensure_mlx_server_running, self.active_model)
            return {"ok": True, "escalated_to": self.active_model, "server": srv}
        return res_dl

    def _dir_has_weights(self, directory: Path) -> bool:
        if not directory.is_dir():
            return False
        for pattern in ("*.safetensors", "*.bin", "*.gguf"):
            for f in directory.glob(pattern):
                try:
                    if f.is_file() and f.stat().st_size > 1_000_000:
                        return True
                except OSError:
                    continue
        return False

    def is_model_cached_locally(self, repo_id: str) -> bool:
        """Check if a local or HuggingFace MLX model has actual weights cached on disk."""
        if not repo_id:
            return False
        direct = Path(repo_id)
        if direct.exists() and self._dir_has_weights(direct):
            return True

        sub_name = repo_id.replace("/", "__")
        for base in (self.models_dir, Path.home() / ".mave" / "models" / "llm"):
            local_sub = base / sub_name
            if local_sub.exists() and self._dir_has_weights(local_sub):
                return True

        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
        folder_name = "models--" + repo_id.replace("/", "--")
        snapshots_dir = hf_cache / folder_name / "snapshots"
        if snapshots_dir.is_dir():
            for snap in snapshots_dir.iterdir():
                if self._dir_has_weights(snap):
                    return True
        return False

    def list_installed_local_models(self) -> list[dict[str, Any]]:
        """List actual local LLM weights present on disk (HF cache, ~/.mave, or Ollama)."""
        installed: list[dict[str, Any]] = []
        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
        if hf_cache.exists():
            for d in hf_cache.iterdir():
                if d.is_dir() and d.name.startswith("models--"):
                    name = d.name[len("models--") :].replace("--", "/")
                    if any(k in name.lower() for k in ("qwen", "gemma", "llama", "smollm", "phi", "mistral")):
                        installed.append({"model": name, "backend": "mlx_hf_cache", "path": str(d)})

        if self.models_dir.exists():
            for d in self.models_dir.iterdir():
                if d.is_dir() and any(d.glob("*.safetensors")):
                    installed.append({"model": d.name.replace("__", "/"), "backend": "mlx_local", "path": str(d)})

        # Check running Ollama tags
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for m in data.get("models", []):
                    installed.append({"model": m.get("name", ""), "backend": "ollama", "size": m.get("size", 0)})
        except Exception:
            pass

        return installed

    def _query_openai_compat_detailed(
        self,
        base_url: str,
        model: str,
        messages: list[dict[str, str]],
        api_key: str = "",
        timeout: float = 4.0,
        temperature: float = 0.72,
        max_tokens: int = 240,
    ) -> tuple[Optional[str], Optional[int]]:
        url = base_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            url = f"{url}/chat/completions"

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip() or None
            comp_tokens = data.get("usage", {}).get("completion_tokens")
            tok_count = int(comp_tokens) if isinstance(comp_tokens, (int, float)) and comp_tokens > 0 else None
            return text, tok_count

    def _query_openai_compat(
        self,
        base_url: str,
        model: str,
        messages: list[dict[str, str]],
        api_key: str = "",
        timeout: float = 4.0,
        temperature: float = 0.72,
        max_tokens: int = 240,
    ) -> Optional[str]:
        text, _ = self._query_openai_compat_detailed(
            base_url,
            model,
            messages,
            api_key=api_key,
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return text

    def _query_ollama_sync(
        self,
        model: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        temperature: float = 0.72,
        max_tokens: int = 240,
    ) -> tuple[Optional[str], Optional[float]]:
        chat_msgs = [{"role": "system", "content": system_prompt}, *[m for m in messages if m["role"] != "system"]]
        payload = {
            "model": model,
            "messages": chat_msgs,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = data.get("message", {}).get("content", "").strip() or None
            tps: Optional[float] = None
            eval_count = data.get("eval_count")
            eval_ns = data.get("eval_duration")
            if isinstance(eval_count, (int, float)) and isinstance(eval_ns, (int, float)) and eval_ns > 0:
                tps = round(float(eval_count) / (float(eval_ns) / 1e9), 2)
            return text, tps

    def _query_mlx_subprocess_sync(self, model_id: str, messages: list[dict[str, str]]) -> Optional[str]:
        """Run one-shot inference via the shared Apple Silicon MLX interpreter if weights are cached."""
        mlx_py = DeviceProfiler.find_mlx_python()
        if not mlx_py or not self.is_model_cached_locally(model_id):
            return None

        script = (
            "import json, sys\n"
            "from mlx_lm import load, generate\n"
            "payload = json.loads(sys.stdin.read())\n"
            "model, tok = load(payload['model'])\n"
            "prompt = tok.apply_chat_template(payload['messages'], tokenize=False, add_generation_prompt=True) "
            "if hasattr(tok, 'apply_chat_template') else payload['messages'][-1]['content']\n"
            "out = generate(model, tok, prompt=prompt, max_tokens=200, verbose=False)\n"
            "print(json.dumps({'text': out}))\n"
        )
        proc = subprocess.run(
            [str(mlx_py), "-c", script],
            input=json.dumps({"model": model_id, "messages": messages}),
            capture_output=True,
            text=True,
            timeout=25.0,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            last_line = proc.stdout.strip().splitlines()[-1]
            return json.loads(last_line).get("text", "").strip() or None
        return None

    async def generate(
        self,
        user_message: str,
        system_prompt: str,
        history: list[dict[str, str]] | None = None,
        prefer_escalated: bool = False,
        task: str = "chat",
        max_tokens: int | None = None,
    ) -> Optional[InferenceResult]:
        """Attempt real neural inference across local mobile-first runtimes and configured endpoints."""
        t0 = time.perf_counter()
        messages = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_message})

        target_model = self.active_model
        if prefer_escalated:
            for esc_candidate in (WORKSTATION_HEAVY_MODEL, LAPTOP_ESCALATED_MODEL):
                if self.is_model_cached_locally(esc_candidate):
                    target_model = self.resolve_local_model_path(esc_candidate)
                    break

        plan = self.optimize_for_model(target_model, task=task)
        self.active_plan = plan
        resolved_max_tokens = max_tokens or (600 if task == "coding" else 240)
        req_timeout = 12.0 if task in ("coding", "reasoning") else 8.0
        loop = asyncio.get_running_loop()

        # 1. Local MLX server (Apple Silicon mobile-tier or escalated local model)
        if self.is_mlx_server_alive():
            try:
                text, tok_count = await loop.run_in_executor(
                    None,
                    lambda: self._query_openai_compat_detailed(
                        self.mlx_server_url,
                        target_model,
                        messages,
                        timeout=req_timeout,
                        temperature=plan.temperature,
                        max_tokens=resolved_max_tokens,
                    ),
                )
                if text:
                    latency = round((time.perf_counter() - t0) * 1000.0, 2)
                    tps = round(tok_count / (latency / 1000.0), 2) if (tok_count and latency > 0) else None
                    self.optimizer.record_observation(
                        model=target_model,
                        task=task,
                        backend="mlx_lm_server",
                        latency_ms=latency,
                        tok_per_sec=tps,
                        kv_bits=plan.kv_bits,
                        draft_model=plan.draft_model,
                    )
                    return InferenceResult(
                        text=text,
                        backend="mlx_lm_server",
                        model=target_model,
                        is_live_neural=True,
                        latency_ms=latency,
                        escalated=prefer_escalated,
                    )
            except Exception:
                pass
        elif (
            not os.environ.get("PYTEST_CURRENT_TEST")
            and plan.backend == "mlx_lm_server"
            and self.profile.has_mlx
            and self.is_model_cached_locally(target_model)
        ):
            # Ensure persistent background MLX server is booting without stalling this turn
            try:
                self.ensure_mlx_server_running(target_model, task=task)
            except Exception:
                pass

        # 1b. Local llama-server (single-binary Metal/CUDA GGUF engine)
        if self.is_llama_server_alive():
            try:
                text, tok_count = await loop.run_in_executor(
                    None,
                    lambda: self._query_openai_compat_detailed(
                        self.llama_server_url,
                        target_model,
                        messages,
                        timeout=req_timeout,
                        temperature=plan.temperature,
                        max_tokens=resolved_max_tokens,
                    ),
                )
                if text:
                    latency = round((time.perf_counter() - t0) * 1000.0, 2)
                    tps = round(tok_count / (latency / 1000.0), 2) if (tok_count and latency > 0) else None
                    self.optimizer.record_observation(
                        model=target_model,
                        task=task,
                        backend="llama_server",
                        latency_ms=latency,
                        tok_per_sec=tps,
                        kv_bits=plan.kv_bits,
                        draft_model=plan.draft_model,
                    )
                    return InferenceResult(
                        text=text,
                        backend="llama_server",
                        model=target_model,
                        is_live_neural=True,
                        latency_ms=latency,
                        escalated=prefer_escalated,
                    )
            except Exception:
                pass
        elif (
            not os.environ.get("PYTEST_CURRENT_TEST")
            and plan.backend == "llama_server"
            and self.profile.has_llama_server
            and os.path.exists(target_model)
        ):
            try:
                self.ensure_llama_server_running(target_model, task=task)
            except Exception:
                pass

        # 2. Local Ollama (pick installed mobile/escalated Qwen model)
        try:
            installed = await loop.run_in_executor(None, self.list_installed_local_models)
            ollama_models = [m["model"] for m in installed if m["backend"] == "ollama"]
            if ollama_models:
                chosen_ollama = next(
                    (m for m in ollama_models if ("3b" in m or "7b" in m or "14b" in m) and prefer_escalated),
                    ollama_models[0],
                )
                text, tps = await loop.run_in_executor(
                    None,
                    lambda: self._query_ollama_sync(
                        chosen_ollama,
                        system_prompt,
                        messages,
                        temperature=plan.temperature,
                        max_tokens=resolved_max_tokens,
                    ),
                )
                if text:
                    latency = round((time.perf_counter() - t0) * 1000.0, 2)
                    self.optimizer.record_observation(
                        model=chosen_ollama,
                        task=task,
                        backend="ollama",
                        latency_ms=latency,
                        tok_per_sec=tps,
                        kv_bits=plan.kv_bits,
                    )
                    return InferenceResult(
                        text=text,
                        backend="ollama",
                        model=chosen_ollama,
                        is_live_neural=True,
                        latency_ms=latency,
                        escalated="3b" in chosen_ollama or "7b" in chosen_ollama or "14b" in chosen_ollama,
                    )
        except Exception:
            pass

        # 3. Direct cached Apple MLX weights via shared venv (opt-in only; cold `import mlx_lm` takes ~30s)
        if (
            os.environ.get("MAVE_ALLOW_MLX_SUBPROCESS") == "1"
            and self.profile.has_mlx
            and self.is_model_cached_locally(target_model)
        ):
            try:
                text = await loop.run_in_executor(
                    None, lambda: self._query_mlx_subprocess_sync(target_model, messages)
                )
                if text:
                    latency = round((time.perf_counter() - t0) * 1000.0, 2)
                    self.optimizer.record_observation(
                        model=target_model,
                        task=task,
                        backend="mlx_subprocess",
                        latency_ms=latency,
                        kv_bits=plan.kv_bits,
                    )
                    return InferenceResult(
                        text=text,
                        backend="mlx_subprocess",
                        model=target_model,
                        is_live_neural=True,
                        latency_ms=latency,
                        escalated=prefer_escalated,
                    )
            except Exception as err:
                log.debug("MLX subprocess note: %s", err)

        # 4. Configured OpenAI-compatible / vLLM / llama.cpp endpoint
        api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("QWEN_API_KEY") or ""
        if os.environ.get("QWEN_ENDPOINT_URL") or api_key:
            try:
                endpoint = os.environ.get("QWEN_ENDPOINT_URL") or "https://api.openai.com/v1"
                model_name = os.environ.get("QWEN_MODEL_NAME", "gpt-4o-mini" if api_key else target_model)
                text, tok_count = await loop.run_in_executor(
                    None,
                    lambda: self._query_openai_compat_detailed(
                        endpoint,
                        model_name,
                        messages,
                        api_key=api_key,
                        timeout=6.0,
                        temperature=plan.temperature,
                        max_tokens=resolved_max_tokens,
                    ),
                )
                if text:
                    latency = round((time.perf_counter() - t0) * 1000.0, 2)
                    tps = round(tok_count / (latency / 1000.0), 2) if (tok_count and latency > 0) else None
                    self.optimizer.record_observation(
                        model=model_name,
                        task=task,
                        backend="openai_compat",
                        latency_ms=latency,
                        tok_per_sec=tps,
                    )
                    return InferenceResult(
                        text=text,
                        backend="openai_compat",
                        model=model_name,
                        is_live_neural=True,
                        latency_ms=latency,
                        escalated=True,
                    )
            except Exception:
                pass

        return None

    def install_model_for_device(
        self,
        target_tier: str = "primary",
        progress_cb: Optional[Callable[[str, int], None]] = None,
    ) -> dict[str, Any]:
        """Install primary mobile brain or escalated LLM strictly honoring device RAM & disk."""
        self.profile = DeviceProfiler.probe(self.models_dir)

        tier_map = {
            "micro": (MOBILE_ULTRA_LIGHT_MODEL, OLLAMA_ULTRA_LIGHT_MODEL, 0.45, 2.0),
            "primary": (MOBILE_PRIMARY_MODEL, OLLAMA_PRIMARY_MODEL, 1.05, 4.0),
            "escalated_3b": (LAPTOP_ESCALATED_MODEL, OLLAMA_ESCALATED_MODEL, 2.1, 8.0),
            "heavy_14b": (WORKSTATION_HEAVY_MODEL, OLLAMA_HEAVY_MODEL, 8.8, 16.0),
        }
        mlx_id, ollama_id, req_gb, min_ram = tier_map.get(target_tier, tier_map["primary"])

        if self.profile.total_ram_gb < min_ram:
            return {
                "ok": False,
                "reason": f"Device has {self.profile.total_ram_gb} GB RAM; tier '{target_tier}' requires {min_ram} GB.",
                "recommended_action": "offload_to_cluster_peer_or_api",
                "profile": self.profile.__dict__,
            }

        if self.profile.free_disk_gb < (req_gb + 0.8):
            return {
                "ok": False,
                "reason": (
                    f"Insufficient free disk ({self.profile.free_disk_gb} GB free, "
                    f"need {req_gb + 0.8:.1f} GB for {mlx_id}). Clean caches or offload to cluster."
                ),
                "recommended_action": "clean_disk_or_offload",
                "profile": self.profile.__dict__,
            }

        # Prefer MLX on Apple Silicon when mlx_lm is installed
        if self.profile.has_mlx:
            mlx_py = DeviceProfiler.find_mlx_python()
            if progress_cb:
                progress_cb(f"Downloading {mlx_id} for Apple Silicon MLX...", 20)
            dest = self.models_dir / mlx_id.replace("/", "__")
            dl_code = (
                "from huggingface_hub import snapshot_download; "
                f"snapshot_download('{mlx_id}', local_dir={str(dest)!r})"
            )
            res = subprocess.run([str(mlx_py), "-c", dl_code], capture_output=True, text=True, timeout=600)
            if res.returncode == 0:
                self.active_model = str(dest)
                if progress_cb:
                    progress_cb(f"Installed {mlx_id}", 100)
                return {"ok": True, "backend": "mlx", "model": mlx_id, "path": str(dest)}
            return {"ok": False, "reason": res.stderr.strip() or "HF download failed"}

        # Fallback to Ollama if installed
        ollama_bin = DeviceProfiler.find_ollama()
        if ollama_bin:
            if progress_cb:
                progress_cb(f"Pulling {ollama_id} via Ollama...", 20)
            res = subprocess.run([str(ollama_bin), "pull", ollama_id], capture_output=True, text=True, timeout=600)
            if res.returncode == 0:
                self.active_model = ollama_id
                if progress_cb:
                    progress_cb(f"Installed {ollama_id}", 100)
                return {"ok": True, "backend": "ollama", "model": ollama_id}
            return {"ok": False, "reason": res.stderr.strip() or "Ollama pull failed"}

        return {
            "ok": False,
            "reason": "No local inference runtime (mlx_lm or ollama) found on this node.",
            "recommended_action": "install_runtime_or_delegate_cluster",
        }
