"""Mave Browser Automation Engine.

Supports:
1. Playwright headless/headed browser control (when installed).
2. macOS Native Safari & Google Chrome active-tab control via injection-safe `osascript` argv.
3. Bounded HTTP page retrieval and clean HTML-to-text extraction for background research.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

log = logging.getLogger("os1.browser_agent")

_MAX_FETCH_BYTES = 2_000_000
_BLOCKED_SCHEMES = {"file", "javascript", "data", "vbscript"}
_BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal"}


@dataclass
class BrowserActionResult:
    ok: bool
    engine: str  # "playwright", "safari", "chrome", "http_fetch"
    url: str = ""
    title: str = ""
    text_snippet: str = ""
    links: list[str] = field(default_factory=list)
    error: str = ""


class BrowserAgent:
    """Unified browser controller for live user tabs and autonomous web work."""

    @staticmethod
    def has_playwright() -> bool:
        try:
            import playwright  # noqa: F401

            return True
        except ImportError:
            return False

    @staticmethod
    def _validate_http_url(url: str) -> tuple[str, str | None]:
        raw = url.strip()
        if not raw or any(c in raw for c in ("\n", "\r", "\x00")) or any(c.isspace() for c in raw):
            return "", "Invalid URL"
        parsed_raw = urlparse(raw)
        if parsed_raw.scheme and parsed_raw.scheme.lower() in _BLOCKED_SCHEMES:
            return "", f"Blocked URL scheme: {parsed_raw.scheme}"
        target = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        parsed = urlparse(target)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return "", f"Invalid HTTP URL: {url}"
        host = (parsed.hostname or "").lower()
        if host in _BLOCKED_HOSTS:
            return "", f"Blocked metadata host: {host}"
        return target, None

    @staticmethod
    def _clean_html(raw_html: str) -> tuple[str, str, list[str]]:
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.I | re.S)
        title = html.unescape(title_m.group(1)).strip() if title_m else ""
        links = re.findall(r'href=["\'](https?://[^"\']+)["\']', raw_html, re.I)[:12]
        stripped = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
        stripped = re.sub(r"<[^>]+>", " ", stripped)
        stripped = html.unescape(re.sub(r"\s{2,}", " ", stripped)).strip()
        return title, stripped[:2400], links

    def fetch_and_read(self, url: str, timeout: float = 6.0) -> BrowserActionResult:
        """Fetch URL directly over HTTP and extract clean readable text & links."""
        target, err = self._validate_http_url(url)
        if err:
            return BrowserActionResult(ok=False, engine="http_fetch", url=url, error=err)

        try:
            req = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0 MAVE-PersonalOS"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(_MAX_FETCH_BYTES).decode("utf-8", errors="ignore")
            title, text, links = self._clean_html(raw)
            return BrowserActionResult(ok=True, engine="http_fetch", url=target, title=title, text_snippet=text, links=links)
        except Exception as exc:
            return BrowserActionResult(ok=False, engine="http_fetch", url=target, error=str(exc))

    def control_macos_browser(
        self,
        browser: str = "Google Chrome",
        url: Optional[str] = None,
        js: Optional[str] = None,
    ) -> BrowserActionResult:
        """Navigate or execute DOM JavaScript inside the user's running Chrome or Safari tab."""
        is_safari = "safari" in browser.lower()
        engine = "safari" if is_safari else "chrome"
        if not shutil.which("osascript"):
            return BrowserActionResult(ok=False, engine=engine, error="osascript unavailable")

        try:
            nav_url = url or ""
            if url:
                nav_url, err = self._validate_http_url(url)
                if err:
                    return BrowserActionResult(ok=False, engine=engine, url=url, error=err)
                if is_safari:
                    nav_script = (
                        'on run argv\ntell application "Safari" to set URL of current tab of front window to (item 1 of argv)\nend run'
                    )
                else:
                    nav_script = (
                        'on run argv\ntell application "Google Chrome" to set URL of active tab of front window to (item 1 of argv)\nend run'
                    )
                nav_res = subprocess.run(
                    ["osascript", "-e", nav_script, "--", nav_url],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                )
                if nav_res.returncode != 0:
                    return BrowserActionResult(
                        ok=False,
                        engine=engine,
                        url=nav_url,
                        error=nav_res.stderr.strip() or f"Failed to navigate {engine}",
                    )

            js_code = js or (
                "JSON.stringify({url: location.href, title: document.title, "
                "text: (document.body ? document.body.innerText : '').slice(0, 1500)})"
            )
            if is_safari:
                read_script = (
                    'on run argv\ntell application "Safari" to do JavaScript (item 1 of argv) in current tab of front window\nend run'
                )
            else:
                read_script = (
                    'on run argv\ntell application "Google Chrome" to execute active tab of front window javascript (item 1 of argv)\nend run'
                )

            res = subprocess.run(
                ["osascript", "-e", read_script, "--", js_code],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if res.returncode == 0 and res.stdout.strip():
                try:
                    data = json.loads(res.stdout.strip())
                    if isinstance(data, dict):
                        return BrowserActionResult(
                            ok=True,
                            engine=engine,
                            url=str(data.get("url", nav_url)),
                            title=str(data.get("title", "")),
                            text_snippet=str(data.get("text", "")),
                        )
                except Exception:
                    pass
                return BrowserActionResult(ok=True, engine=engine, url=nav_url, text_snippet=res.stdout.strip()[:1500])

            return BrowserActionResult(
                ok=False,
                engine=engine,
                url=nav_url,
                error=res.stderr.strip() or "Browser JS returned empty",
            )
        except Exception as err:
            return BrowserActionResult(ok=False, engine=engine, error=str(err))

    async def navigate_and_extract(self, url: str, click_selector: Optional[str] = None) -> BrowserActionResult:
        """Run Playwright if installed, otherwise offload bounded HTTP fetch to a worker thread."""
        target, err = self._validate_http_url(url)
        if err:
            return BrowserActionResult(ok=False, engine="http_fetch", url=url, error=err)

        if self.has_playwright():
            try:
                from playwright.async_api import async_playwright

                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(headless=True)
                    try:
                        page = await browser.new_page()
                        await page.goto(target, timeout=12000)
                        if click_selector:
                            await page.click(click_selector, timeout=4000)
                        title = await page.title()
                        text = await page.inner_text("body")
                        final_url = page.url
                        return BrowserActionResult(
                            ok=True,
                            engine="playwright",
                            url=final_url,
                            title=title,
                            text_snippet=text[:2400],
                        )
                    finally:
                        await browser.close()
            except Exception as err_pw:
                log.debug("Playwright fallback to HTTP fetch: %s", err_pw)

        return await asyncio.to_thread(self.fetch_and_read, target)


browser_agent = BrowserAgent()
