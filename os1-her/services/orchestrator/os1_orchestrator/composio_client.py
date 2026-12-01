"""Async Composio v3 Tool Router client for OS1 Orchestrator.

Uses Composio v3 Tool Router sessions (`POST /api/v3/tool_router/session`), which support:
- Zero-setup Managed OAuth Connect Links (`POST /session/{sid}/link`)
- Connected account status sync (`GET /api/v3/connected_accounts`)
- Safety-capped tool execution (`POST /session/{sid}/execute`) enforcing:
  * Per-call USD payment cap (`OS1_MAX_PAYMENT_USD`, default 25.00 USD) + explicit currency/units
  * Outbound message recipient allowlist (`OS1_ALLOWED_RECIPIENTS`) when configured
  * Bounded batch execution on Gmail trash/untrash
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

import httpx

log = logging.getLogger("os1.composio")

BASE_URL = "https://backend.composio.dev"
DEFAULT_MAX_PAYMENT_USD = 25.0
PAYMENT_HINTS = ("pay", "charge", "transfer", "refund", "invoice", "checkout", "payout", "stripe")
MESSAGE_HINTS = ("send_email", "send_message", "post_message", "reply", "dm", "sms")
MAX_BATCH_IDS = 50


class ComposioClient:
    def __init__(self, *, api_key: str | None = None, user_id: str | None = None) -> None:
        self._api_key = api_key
        self._user_id = user_id
        self._session_id: str | None = None

    @property
    def api_key(self) -> str:
        return self._api_key if self._api_key is not None else os.environ.get("COMPOSIO_API_KEY", "").strip()

    @property
    def user_id(self) -> str:
        return self._user_id if self._user_id is not None else os.environ.get("OS1_SESSION_KEY", "os1-primary")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "Content-Type": "application/json"}

    @staticmethod
    def _safe_json(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except Exception:
            return {"raw": resp.text[:400]}

    @staticmethod
    def check_payment_guard(tool_slug: str, arguments: dict[str, Any]) -> str | None:
        """Enforce explicit USD currency + units and per-call USD cap on payment/money actions."""
        low_slug = tool_slug.lower()
        if not any(h in low_slug for h in PAYMENT_HINTS):
            return None

        try:
            cap_usd = float(os.environ.get("OS1_MAX_PAYMENT_USD", str(DEFAULT_MAX_PAYMENT_USD)))
        except ValueError:
            cap_usd = DEFAULT_MAX_PAYMENT_USD

        currency = str(arguments.get("currency") or "").upper().strip()
        has_cents = "amount_cents" in arguments
        has_usd = "amount_usd" in arguments
        if not currency or not (has_cents or has_usd):
            return (
                "Payment actions MUST specify explicit `currency` (e.g. 'USD') AND `amount_cents` "
                "(integer cents) or `amount_usd` (explicit USD float) — ambiguous `amount` values are rejected."
            )
        if currency != "USD":
            return f"Only USD payments are permitted under OS1_MAX_PAYMENT_USD cap (got currency={currency!r})."
        try:
            usd = (int(arguments["amount_cents"]) / 100.0) if has_cents else float(arguments["amount_usd"])
        except (TypeError, ValueError):
            return "Invalid numeric payment amount."
        if usd <= 0:
            return "Payment amount must be positive."
        if usd > cap_usd:
            return f"Payment of ${usd:.2f} USD exceeds per-call cap OS1_MAX_PAYMENT_USD=${cap_usd:.2f}."
        return None

    @staticmethod
    def check_recipient_allowlist(tool_slug: str, arguments: dict[str, Any]) -> str | None:
        """When OS1_ALLOWED_RECIPIENTS is set, block outbound messages to recipients outside the allowlist."""
        if not any(h in tool_slug.lower() for h in MESSAGE_HINTS):
            return None
        raw_allow = os.environ.get("OS1_ALLOWED_RECIPIENTS", "").strip()
        if not raw_allow:
            return None
        allowed = {r.strip().lower() for r in raw_allow.split(",") if r.strip()}
        recipient = str(
            arguments.get("recipient_email")
            or arguments.get("to")
            or arguments.get("recipient")
            or arguments.get("channel")
            or ""
        ).strip().lower()
        if not recipient:
            return "Outbound message requires an explicit recipient field (`to`, `recipient_email`, or `channel`)."
        if recipient not in allowed:
            return f"Recipient '{recipient}' is not in OS1_ALLOWED_RECIPIENTS allowlist."
        return None

    async def ensure_session(self, *, force_new: bool = False) -> str:
        if self._session_id and not force_new:
            return self._session_id
        async with httpx.AsyncClient(base_url=BASE_URL, headers=self._headers(), timeout=15.0) as client:
            r = await client.post("/api/v3/tool_router/session", json={"user_id": self.user_id})
            r.raise_for_status()
            data = self._safe_json(r)
            sid = data.get("session_id") if isinstance(data, dict) else None
            if not sid:
                raise RuntimeError("Composio session response missing session_id")
            self._session_id = str(sid)
            return self._session_id

    async def create_connect_link(self, toolkit: str) -> dict[str, Any]:
        clean_tk = toolkit.strip().lower()
        if not clean_tk:
            return {"ok": False, "configured": self.configured, "error": "Toolkit slug cannot be empty."}
        if not self.configured:
            return {"ok": False, "configured": False, "message": "COMPOSIO_API_KEY is not configured."}
        try:
            sid = await self.ensure_session()
            async with httpx.AsyncClient(base_url=BASE_URL, headers=self._headers(), timeout=15.0) as client:
                r = await client.post(
                    f"/api/v3/tool_router/session/{sid}/link",
                    json={"toolkit": clean_tk},
                )
                data = self._safe_json(r)
                if r.is_success and isinstance(data, dict):
                    return {
                        "ok": True,
                        "configured": True,
                        "toolkit": clean_tk,
                        "redirect_url": data.get("redirect_url"),
                        "connected_account_id": data.get("connected_account_id"),
                        "link_token": data.get("link_token"),
                    }
                return {"ok": False, "configured": True, "error": data}
        except Exception as exc:  # noqa: BLE001
            log.warning("create_connect_link(%s) failed: %s", clean_tk, exc)
            return {"ok": False, "configured": True, "error": str(exc)}

    async def list_active_toolkits(self) -> dict[str, dict[str, Any]]:
        """Return `{toolkit_slug: {id, status, account_label}}` for active connected accounts."""
        if not self.configured:
            return {}
        try:
            async with httpx.AsyncClient(base_url=BASE_URL, headers=self._headers(), timeout=15.0) as client:
                r = await client.get("/api/v3/connected_accounts", params={"user_ids": self.user_id, "limit": 50})
                if not r.is_success:
                    return {}
                body = self._safe_json(r)
                if not isinstance(body, dict):
                    return {}
                out: dict[str, dict[str, Any]] = {}
                for item in body.get("items") or []:
                    if not isinstance(item, dict):
                        continue
                    status = str(item.get("status") or "").upper()
                    if status != "ACTIVE":
                        continue
                    tk = item.get("toolkit")
                    slug = (tk.get("slug") if isinstance(tk, dict) else str(tk or "")).lower()
                    if slug:
                        out[slug] = {
                            "id": item.get("id"),
                            "status": status,
                            "account_label": str(item.get("label") or item.get("user_id") or "Connected"),
                        }
                return out
        except Exception as exc:  # noqa: BLE001
            log.debug("list_active_toolkits failed: %s", exc)
            return {}

    async def execute_tool(self, tool_slug: str, arguments: dict[str, Any]) -> dict[str, Any]:
        clean_slug = tool_slug.strip()
        if not clean_slug:
            return {"ok": False, "error": "Tool slug cannot be empty."}
        args = arguments if isinstance(arguments, dict) else {}

        # Enforce hard safety caps & recipient allowlists BEFORE checking API key / network
        if err := self.check_payment_guard(clean_slug, args):
            return {"ok": False, "blocked_by_cap": True, "error": err}
        if err := self.check_recipient_allowlist(clean_slug, args):
            return {"ok": False, "blocked_by_allowlist": True, "error": err}

        if not self.configured:
            return {"ok": False, "error": "COMPOSIO_API_KEY is not configured."}
        try:
            sid = await self.ensure_session()
            async with httpx.AsyncClient(base_url=BASE_URL, headers=self._headers(), timeout=25.0) as client:
                r = await client.post(
                    f"/api/v3/tool_router/session/{sid}/execute",
                    json={"tool_slug": clean_slug, "arguments": args},
                )
                data = self._safe_json(r)
                if r.is_success:
                    return {"ok": True, "data": data}
                if r.status_code == 400 and "No active connection" in json.dumps(data):
                    sid = await self.ensure_session(force_new=True)
                    r2 = await client.post(
                        f"/api/v3/tool_router/session/{sid}/execute",
                        json={"tool_slug": clean_slug, "arguments": args},
                    )
                    data2 = self._safe_json(r2)
                    if r2.is_success:
                        return {"ok": True, "data": data2}
                    return {"ok": False, "status": r2.status_code, "error": data2}
                return {"ok": False, "status": r.status_code, "error": data}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def fetch_gmail_inbox(self, limit: int = 12) -> dict[str, Any]:
        """Fetch recent Gmail inbox messages and normalize them into OS1 Spatial Inbox tiles."""
        safe_limit = max(1, min(50, int(limit)))
        res = await self.execute_tool("GMAIL_FETCH_EMAILS", {"max_results": safe_limit, "query": "in:inbox"})
        if not res.get("ok"):
            return res
        payload = res.get("data") or {}
        inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        raw_msgs = (inner.get("messages") or inner.get("emails") or []) if isinstance(inner, dict) else []
        items: list[dict[str, Any]] = []
        for idx, m in enumerate(raw_msgs[:safe_limit], start=1):
            if not isinstance(m, dict):
                continue
            preview = m.get("preview")
            snippet = (
                preview.get("body")
                if isinstance(preview, dict)
                else (m.get("snippet") or m.get("messageText") or "")
            )
            sender = str(m.get("sender") or m.get("from") or "Unknown").strip()
            if "<" in sender:
                name_part = sender.split("<", 1)[0].strip().strip('"')
                sender = name_part or sender.split("<", 1)[1].rstrip(">")
            items.append(
                {
                    "id": str(m.get("messageId") or m.get("id") or f"gmail_{idx}"),
                    "number": idx,
                    "sender": sender,
                    "subject": str(m.get("subject") or "(No subject)").strip(),
                    "snippet": str(snippet or "").strip()[:240],
                    "received_at": str(m.get("messageTimestamp") or m.get("date") or ""),
                }
            )
        return {"ok": True, "items": items}

    async def _batch_gmail_tool(self, tool_slug: str, message_ids: list[str]) -> list[dict[str, Any]]:
        clean_ids = [str(mid).strip() for mid in message_ids if str(mid).strip()][:MAX_BATCH_IDS]
        if not clean_ids:
            return []
        sem = asyncio.Semaphore(5)

        async def _run_one(mid: str) -> dict[str, Any]:
            async with sem:
                return await self.execute_tool(tool_slug, {"message_id": mid})

        return list(await asyncio.gather(*(_run_one(mid) for mid in clean_ids)))

    async def trash_gmail(self, message_ids: list[str]) -> list[dict[str, Any]]:
        return await self._batch_gmail_tool("GMAIL_MOVE_TO_TRASH", message_ids)

    async def untrash_gmail(self, message_ids: list[str]) -> list[dict[str, Any]]:
        return await self._batch_gmail_tool("GMAIL_UNTRASH", message_ids)
