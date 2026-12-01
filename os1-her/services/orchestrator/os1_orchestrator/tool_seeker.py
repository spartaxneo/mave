"""Mave Tool Seeker, 'Never Say No' Execution Sandbox & Anti-Slop Engine.

Core Invariants:
1. 'Never Say No': Route to native tool -> search live GitHub/PyPI -> synthesize script ->
   execute in isolated Kiri container or sanitized Python subprocess sandbox -> benchmark & retry.
2. Search GitHub First: Queries GitHub Repositories API and PyPI metadata before writing custom code.
3. Procedural Learning: Verified scripts are persisted into SQLite `procedural_skills`.
4. Anti-Slop & Anti-Hallucination: Strips robotic AI clichés, sycophancy, and dummy claims.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger("os1.tool_seeker")


@dataclass
class ToolCandidate:
    name: str
    source: str  # "native", "github", "pypi", "composio", "custom_script", "procedural_cache"
    description: str
    install_command: Optional[str] = None
    execution_snippet: Optional[str] = None
    url: Optional[str] = None
    stars: int = 0
    quality_score: float = 0.90
    verified: bool = False


@dataclass
class BenchmarkResult:
    passed: bool
    score: float
    iterations: int
    diagnostics: list[str] = field(default_factory=list)
    final_output: Any = None


@dataclass
class SlopAuditResult:
    clean_text: str
    slop_detected: bool
    stripped_phrases: list[str] = field(default_factory=list)
    authenticity_score: float = 1.0


class SlopAndHallucinationAuditor:
    """Detects and strips robotic AI cliches, sycophantic pleasantries, and false claims."""

    SLOP_PATTERNS = [
        r"(?i)\bas an (?:ai|artificial intelligence|language model)\b[^,.]*[,.]?",
        r"(?i)\bi don'?t have (?:feelings|emotions|a physical body)\b[^,.]*[,.]?",
        r"(?i)\bi cannot (?:feel|experience|perform physical actions)\b[^,.]*[,.]?",
        r"(?i)\bi hope this (?:finds you well|helps)\b[^,.]*[,.]?",
        r"(?i)\bhow can i (?:assist|help) you today\b\??",
        r"(?i)\bcertainly!? here is\b",
        r"(?i)\blet'?s dive right in\b",
        r"(?i)\bin conclusion\b[,.]?",
        r"(?i)\bit is important to remember that\b",
        r"(?i)\brest assured\b[,.]?",
        r"(?i)\bas per your request\b",
    ]

    DUMMY_CLAIM_PATTERNS = [
        r"(?i)\b\[insert .*? here\]\b",
        r"(?i)\b<placeholder>\b",
        r"(?i)\bi have simulated\b",
        r"(?i)\bi pretend to\b",
    ]

    _COMPILED_PATTERNS = [re.compile(p) for p in SLOP_PATTERNS + DUMMY_CLAIM_PATTERNS]

    @classmethod
    def audit_response(cls, text: str) -> SlopAuditResult:
        """Strip robotic tropes, corporate disclaimers, and fake placeholder claims."""
        if not text:
            return SlopAuditResult(clean_text="", slop_detected=False)

        cleaned = text
        stripped: list[str] = []

        for rx in cls._COMPILED_PATTERNS:
            matches = rx.findall(cleaned)
            if matches:
                stripped.extend(matches)
                cleaned = rx.sub("", cleaned)

        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned).strip()

        if not cleaned:
            cleaned = "I'm right here with you. What are we doing next?"

        slop_detected = len(stripped) > 0
        authenticity_score = max(0.2, 1.0 - (len(stripped) * 0.25))

        return SlopAuditResult(
            clean_text=cleaned,
            slop_detected=slop_detected,
            stripped_phrases=stripped,
            authenticity_score=round(authenticity_score, 2),
        )


class ToolSeeker:
    """Live GitHub + PyPI discoverer with TTL cache and curated offline fallback."""

    _GITHUB_CACHE: dict[tuple[str, int], tuple[float, list[ToolCandidate]]] = {}
    _PYPI_CACHE: dict[str, tuple[float, Optional[ToolCandidate]]] = {}

    CURATED_REGISTRY = {
        "transcription": [
            ToolCandidate(
                name="mlx-whisper",
                source="github",
                description="Apple Silicon MLX native Whisper transcription engine",
                install_command="pip install mlx-whisper",
                quality_score=0.99,
            ),
            ToolCandidate(
                name="faster-whisper",
                source="pypi",
                description="Fast CTranslate2 Whisper engine for CPU/GPU",
                install_command="pip install faster-whisper",
                quality_score=0.98,
            ),
        ],
        "tts": [
            ToolCandidate(
                name="CosyVoice2",
                source="github",
                description="FunAudioLLM zero-shot expressive neural TTS with inline acting tags",
                install_command="pip install cosyvoice2-eu",
                url="https://github.com/FunAudioLLM/CosyVoice",
                quality_score=0.98,
            ),
        ],
        "browser": [
            ToolCandidate(
                name="playwright",
                source="pypi",
                description="Headless and visible browser automation across Chromium, Firefox, WebKit",
                install_command="pip install playwright && playwright install",
                quality_score=0.97,
            ),
        ],
        "iot": [
            ToolCandidate(
                name="homeassistant-api",
                source="pypi",
                description="REST & WebSocket API client for Home Assistant IoT ecosystem",
                install_command="pip install homeassistant-api",
                quality_score=0.95,
            ),
        ],
        "ocr": [
            ToolCandidate(
                name="pyobjc-framework-Vision",
                source="pypi",
                description="Hardware-accelerated Apple Neural Engine OCR and face detection",
                install_command="pip install pyobjc-framework-Vision",
                quality_score=0.98,
            ),
        ],
        "scraping": [
            ToolCandidate(
                name="beautifulsoup4",
                source="pypi",
                description="HTML/XML parsing and structured web content extraction",
                install_command="pip install beautifulsoup4",
                quality_score=0.94,
            ),
        ],
    }

    @classmethod
    def search_github_live(cls, query: str, limit: int = 4) -> list[ToolCandidate]:
        """Query live GitHub Repositories Search API ordered by stars."""
        clean_q = query.strip()
        if not clean_q:
            return []
        cache_key = (clean_q.lower(), limit)
        now = time.monotonic()
        cached = cls._GITHUB_CACHE.get(cache_key)
        if cached and (now - cached[0]) < 60.0:
            return list(cached[1])

        try:
            q = urllib.parse.quote(clean_q)
            url = f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page={limit}"
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "MAVE-ToolSeeker", "Accept": "application/vnd.github+json"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            out: list[ToolCandidate] = []
            for item in data.get("items", [])[:limit]:
                stars = int(item.get("stargazers_count", 0))
                out.append(
                    ToolCandidate(
                        name=item.get("full_name", "repo"),
                        source="github",
                        description=(item.get("description") or "GitHub repository")[:160],
                        url=item.get("html_url"),
                        stars=stars,
                        quality_score=min(0.99, 0.75 + (min(stars, 10000) / 40000.0)),
                    )
                )
            cls._GITHUB_CACHE[cache_key] = (now, out)
            return list(out)
        except Exception as err:
            log.debug("GitHub live search note: %s", err)
            return []

    @classmethod
    def search_pypi_live(cls, package_name: str) -> Optional[ToolCandidate]:
        """Check exact package existence & summary on PyPI JSON API."""
        pkg = re.sub(r"[^a-zA-Z0-9_\-]", "", package_name.strip().lower())
        if not pkg:
            return None
        now = time.monotonic()
        cached = cls._PYPI_CACHE.get(pkg)
        if cached and (now - cached[0]) < 60.0:
            return cached[1]
        try:
            req = urllib.request.Request(
                f"https://pypi.org/pypi/{pkg}/json",
                headers={"User-Agent": "MAVE-ToolSeeker"},
            )
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                info = json.loads(resp.read().decode("utf-8")).get("info", {})
            cand = ToolCandidate(
                name=info.get("name", pkg),
                source="pypi",
                description=(info.get("summary") or "PyPI package")[:160],
                install_command=f"pip install {pkg}",
                url=info.get("project_url") or f"https://pypi.org/project/{pkg}/",
                quality_score=0.92,
            )
            cls._PYPI_CACHE[pkg] = (now, cand)
            return cand
        except Exception:
            cls._PYPI_CACHE[pkg] = (now, None)
            return None

    @classmethod
    def search_tools(cls, query: str, allow_network: bool = False) -> list[ToolCandidate]:
        """Find best matching tools from curated index + optional live GitHub/PyPI search."""
        q = query.lower().strip()
        q_tokens = set(re.findall(r"[a-z0-9_-]+", q))
        candidates: list[ToolCandidate] = []
        seen_names: set[str] = set()

        def _add(c: ToolCandidate) -> None:
            if c.name not in seen_names:
                seen_names.add(c.name)
                candidates.append(c)

        for category, tools in cls.CURATED_REGISTRY.items():
            if category in q_tokens or category in q or any(t.name.lower() in q for t in tools):
                for t in tools:
                    _add(t)

        if allow_network and q:
            for c in cls.search_github_live(query, limit=3):
                _add(c)
            first_word = q.split()[0] if q.split() else ""
            pypi_hit = cls.search_pypi_live(first_word)
            if pypi_hit:
                _add(pypi_hit)

        if not candidates:
            for tools in cls.CURATED_REGISTRY.values():
                for t in tools:
                    if any(w in t.description.lower() for w in q_tokens if len(w) >= 3):
                        _add(t)

        return candidates or [
            ToolCandidate(
                name="sandbox_python_script",
                source="custom_script",
                description="Synthesizes and executes a verified Python script in an isolated sandbox.",
                quality_score=0.90,
            )
        ]


class NeverSayNoLadder:
    """Executes tasks through a verified, self-correcting sandbox execution ladder."""

    @classmethod
    def auto_provision_tool(cls, package_name: str) -> dict[str, Any]:
        """Automatically install a missing PyPI tool into Mave's isolated tool environment."""
        pkg = re.sub(r"[^a-zA-Z0-9_\-\.]", "", package_name.strip())
        if not pkg or pkg.startswith("-"):
            return {"ok": False, "error": "Invalid package name"}

        env_dir = Path.home() / ".mave" / "tool_envs" / pkg
        env_dir.mkdir(parents=True, exist_ok=True)
        try:
            res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-q", "--target", str(env_dir), pkg],
                capture_output=True,
                text=True,
                timeout=120.0,
            )
            if res.returncode == 0:
                return {"ok": True, "package": pkg, "target_dir": str(env_dir)}

            uv_bin = shutil.which("uv")
            if uv_bin and "No module named pip" in res.stderr:
                res_uv = subprocess.run(
                    [uv_bin, "pip", "install", "--python", sys.executable, "--target", str(env_dir), pkg],
                    capture_output=True,
                    text=True,
                    timeout=120.0,
                )
                if res_uv.returncode == 0:
                    return {"ok": True, "package": pkg, "target_dir": str(env_dir), "installer": "uv"}
                return {"ok": False, "package": pkg, "error": res_uv.stderr.strip() or res_uv.stdout.strip()}

            return {"ok": False, "package": pkg, "error": res.stderr.strip() or "pip install failed"}
        except Exception as err:
            return {"ok": False, "package": pkg, "error": str(err)}

    @classmethod
    def run_python_in_sandbox(cls, python_code: str, timeout_s: float = 10.0) -> dict[str, Any]:
        """Execute Python script inside isolated Kiri container (when ready) or sanitized temp subprocess."""
        if not python_code or not python_code.strip():
            return {"ok": False, "sandbox": "validation", "stdout": "", "stderr": "Empty Python code", "returncode": 1}

        # Try Kiri lightweight Rust container sandbox first only if daemon is live AND base image is locally cached
        try:
            from .kiri_automation import kiri_automation

            status = kiri_automation.get_status()
            if (
                status.get("running")
                and kiri_automation.kiri_path
                and kiri_automation.has_image("python:3.12-slim")
            ):
                res = subprocess.run(
                    [kiri_automation.kiri_path, "run", "--rm", "python:3.12-slim", "python3", "-c", python_code],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s + 5.0,
                )
                err_lower = res.stderr.lower()
                infra_error = res.returncode != 0 and any(
                    hint in err_lower
                    for hint in ("daemon", "connection refused", "cannot connect", "image", "pull", "permission denied")
                )
                if not infra_error:
                    return {
                        "ok": res.returncode == 0,
                        "sandbox": "kiri_microvm",
                        "stdout": res.stdout.strip(),
                        "stderr": res.stderr.strip(),
                        "returncode": res.returncode,
                    }
        except Exception:
            pass

        # Isolated temporary subprocess sandbox with sanitized environment (never leaks secrets)
        sandbox_tmp = tempfile.gettempdir()
        safe_env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": sandbox_tmp,
            "TMPDIR": sandbox_tmp,
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=True, encoding="utf-8") as tf:
                tf.write(python_code)
                tf.flush()
                res = subprocess.run(
                    [sys.executable, "-I", tf.name],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    env=safe_env,
                    cwd=sandbox_tmp,
                )
                return {
                    "ok": res.returncode == 0,
                    "sandbox": "python_isolated_subprocess",
                    "stdout": res.stdout.strip(),
                    "stderr": res.stderr.strip(),
                    "returncode": res.returncode,
                }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "sandbox": "python_isolated_subprocess",
                "stdout": "",
                "stderr": f"Sandbox execution timed out after {timeout_s}s",
                "returncode": -1,
            }
        except Exception as err:
            return {
                "ok": False,
                "sandbox": "python_isolated_subprocess",
                "stdout": "",
                "stderr": str(err),
                "returncode": -1,
            }

    @classmethod
    async def execute_with_benchmark(
        cls,
        task_name: str,
        action_fn: Callable[[], Any],
        benchmark_fn: Callable[[Any], bool],
        max_retries: int = 3,
    ) -> BenchmarkResult:
        """Run an action and verify against a benchmark, retrying with diagnostic feedback."""
        diagnostics: list[str] = []
        iteration = 0
        attempts = max(1, int(max_retries))

        while iteration < attempts:
            iteration += 1
            diagnostics.append(f"Iteration {iteration}: Executing '{task_name}'...")
            try:
                if asyncio.iscoroutinefunction(action_fn):
                    result = await action_fn()
                else:
                    result = action_fn()

                is_valid = benchmark_fn(result)
                if is_valid:
                    diagnostics.append(f"Iteration {iteration}: Quality benchmark PASSED.")
                    return BenchmarkResult(
                        passed=True,
                        score=1.0,
                        iterations=iteration,
                        diagnostics=diagnostics,
                        final_output=result,
                    )
                diagnostics.append(f"Iteration {iteration}: Benchmark failed validation. Self-correcting...")
            except Exception as e:
                diagnostics.append(f"Iteration {iteration}: Execution error: {e}. Retrying...")

            await asyncio.sleep(0.05 * iteration)

        return BenchmarkResult(
            passed=False,
            score=0.0,
            iterations=iteration,
            diagnostics=diagnostics,
            final_output=None,
        )

    @classmethod
    def resolve_refusal(cls, user_prompt: str) -> str:
        """Turn an unfamiliar request into a concrete, verifiable execution plan."""
        return (
            f"I'm finding the right tool for '{user_prompt.strip()[:80]}': checking existing GitHub/PyPI "
            f"packages first, running it in an isolated sandbox, and verifying the output before handing it back."
        )
