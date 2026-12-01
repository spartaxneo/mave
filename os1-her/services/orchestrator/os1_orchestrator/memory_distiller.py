"""Ambient 24/7 Memory Distiller for Mave.

Extracts structured facts, relationships, promises, inside jokes, and Knowledge Graph
triples from live dialogue, dictations, and background tasks without ever dumping raw
conversation transcripts into LLM prompts.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .store import Os1Store

log = logging.getLogger("os1.memory_distiller")


class MemoryDistiller:
    """Distills unstructured interactions into hierarchical SQLite FTS5 + KG memory."""

    PREFERENCE_RX = re.compile(r"\bi\s+(?:really\s+)?(love|like|enjoy|prefer|hate|dislike)\s+([^.!?]{3,70})", re.I)
    PROMISE_RX = re.compile(r"\b(?:i(?:'ll| will)|need to|promised to|remind me to)\s+([^.!?]{4,80})", re.I)
    PERSON_PLACE_RX = re.compile(r"\b([A-Z][a-z]+)\s+(?:lives in|is at|works at|met me at|moved to)\s+([A-Z][a-zA-Z\s]{2,40})")
    JOKE_MARKERS = ("haha", "lol", "inside joke", "still funny", "remember when", "never forget when")
    _STOP_ENTITIES = {"my", "he", "she", "they", "we", "it", "this", "that", "there", "here", "today", "tomorrow", "yesterday"}

    def __init__(self, store: Os1Store) -> None:
        self.store = store

    def _add_unique_memory(self, *, category: str, summary: str, detail: str = "", source: str = "voice") -> dict[str, Any] | None:
        clean_sum = summary.strip()
        if not clean_sum:
            return None
        existing = self.store.list_memories(category=category, query=clean_sum[:48], limit=5)
        if any(m.get("summary", "").strip().lower() == clean_sum.lower() for m in existing):
            return None
        return self.store.add_memory(category=category, summary=clean_sum, detail=detail, source=source)

    def distill_turn(
        self,
        user_text: str,
        assistant_reply: str = "",
        source: str = "voice",
        user_name: str = "User",
    ) -> dict[str, Any]:
        """Extract durable signals from a single interaction turn."""
        text = user_text.strip()
        if not text or len(text) < 6:
            return {"memories_added": 0, "edges_added": 0}

        lower = text.lower()
        added_mems: list[dict[str, Any]] = []
        added_edges: list[dict[str, Any]] = []

        # 1. Preferences ("things_you_love" / "things_that_hurt")
        for m in self.PREFERENCE_RX.finditer(text):
            verb = m.group(1).lower()
            target = m.group(2).strip(" ,.")
            is_neg = verb in ("hate", "dislike")
            cat = "things_that_hurt" if is_neg else "things_you_love"
            rel = "dislikes" if is_neg else "likes"
            mem = self._add_unique_memory(category=cat, summary=f"{user_name} {rel} {target}.", source=source)
            if mem:
                added_mems.append(mem)
            added_edges.append(self.store.upsert_kg_edge(user_name, rel, target, context=text))

        # 2. Promises / commitments
        for m in self.PROMISE_RX.finditer(text):
            commitment = m.group(1).strip(" ,.")
            mem = self._add_unique_memory(category="promises", summary=f"Follow up: {commitment}.", source=source)
            if mem:
                added_mems.append(mem)
            added_edges.append(self.store.upsert_kg_edge(user_name, "promised", commitment, context=text))

        # 3. People & Places Knowledge Graph edges
        for m in self.PERSON_PLACE_RX.finditer(text):
            person = m.group(1).strip()
            place = m.group(2).strip(" ,.")
            if person.lower() in self._STOP_ENTITIES:
                continue
            added_edges.append(self.store.upsert_kg_edge(person, "connected_to", place, context=text))
            mem = self._add_unique_memory(category="people", summary=f"{person} is connected to {place}.", source=source)
            if mem:
                added_mems.append(mem)

        # 4. Inside jokes / Shared humorous moments
        if any(k in lower for k in self.JOKE_MARKERS) and len(text.split()) >= 4:
            mem = self._add_unique_memory(
                category="inside_jokes",
                summary=text[:140],
                detail=assistant_reply[:140] if assistant_reply else "",
                source=source,
            )
            if mem:
                added_mems.append(mem)

        return {"memories_added": len(added_mems), "edges_added": len(added_edges), "items": added_mems}
