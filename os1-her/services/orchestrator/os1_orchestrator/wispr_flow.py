"""Wispr Flow speech-to-text post-processor & formatting engine.

Implements the complete Wispr Flow feature set:
1. Dictionary correction pass compliant with shared/dictionary-test-vectors.json
2. Disfluency & filler word stripping ("um", "uh", "like", "you know", stutter reduction)
3. Smart punctuation, capitalization, and formatting (preserving URLs & emails)
4. Numbers, currency, dates, and email address normalization
5. Developer & code mode (camelCase, snake_case, arrows, brackets)
6. Command mode vs Dictation mode ("make this formal", "fix grammar")
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("os1.wispr_flow")


@dataclass
class DictionaryEntry:
    kind: str  # "correction" or "term"
    write: str
    hear: str = ""
    is_enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DictionaryEntry:
        return cls(
            kind=data.get("kind", "correction"),
            write=data.get("write", ""),
            hear=data.get("hear", ""),
            is_enabled=data.get("isEnabled", True),
        )


@dataclass
class CorrectionHit:
    to: str
    count: int


@dataclass
class WisprResult:
    text: str
    raw_text: str
    corrections: list[CorrectionHit] = field(default_factory=list)
    mode: str = "dictation"  # "dictation" or "command"
    command_intent: str | None = None


FILLERS = [
    r"\b(um+)\b",
    r"\b(uh+)\b",
    r"\b(er+)\b",
    r"\b(ah+)\b",
    r"\b(you know)\b",
    r"\b(so basically)\b",
    r"\b(like,?\s+I mean)\b",
]


def _build_spoken_numbers() -> dict[str, str]:
    ones = {
        "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
        "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
        "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
        "eighteen": 18, "nineteen": 19,
    }
    tens = {
        "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
        "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    }
    out: dict[str, str] = {k: str(v) for k, v in ones.items()}
    for t_word, t_val in tens.items():
        out[t_word] = str(t_val)
        for o_word, o_val in ones.items():
            if 1 <= o_val <= 9:
                out[f"{t_word} {o_word}"] = str(t_val + o_val)
                out[f"{t_word}-{o_word}"] = str(t_val + o_val)
    out.update({
        "hundred": "100",
        "one hundred": "100",
        "thousand": "1000",
        "one thousand": "1000",
        "million": "1000000",
    })
    return out


SPOKEN_NUMBERS: dict[str, str] = _build_spoken_numbers()
_SORTED_SPOKEN_NUMBERS = sorted(SPOKEN_NUMBERS.items(), key=lambda x: len(x[0]), reverse=True)


class DictionaryEngine:
    """Dictionary replacement engine strictly following shared/dictionary-test-vectors.json rules."""

    def __init__(self, entries: list[DictionaryEntry] | None = None):
        self.entries: list[DictionaryEntry] = entries or []
        self._compiled_sig: tuple[tuple[str, str, str, bool], ...] | None = None
        self._compiled_rules: list[tuple[re.Pattern[str], str]] = []

    def load_from_json(self, json_path: Path | str) -> None:
        path = Path(json_path)
        if not path.exists():
            log.warning("Dictionary file not found: %s", path)
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        if "cases" in data:
            loaded: list[DictionaryEntry] = []
            for case in data["cases"]:
                for e in case.get("entries", []):
                    loaded.append(DictionaryEntry.from_dict(e))
            self.entries = loaded
        elif "entries" in data:
            self.entries = [DictionaryEntry.from_dict(e) for e in data["entries"]]
        self._compiled_sig = None

    @staticmethod
    def _build_regex_pattern(hear: str) -> str:
        """Build regex that satisfies:
        - Whole matches only (boundaries: not preceded or followed by unicode letters/digits)
        - Glued words match (spaces, hyphens, or nothing between words)
        - Possessives still match ('s or ' allowed at end)
        """
        parts = [re.escape(p) for p in re.split(r"[\s\-]+", hear) if p]
        if not parts:
            return ""
        sep = r"(?:[\s\-]*)"
        core = sep.join(parts)
        return rf"(?<![\w])({core})(?:('s|'S|'))?(?![\w])"

    def _ensure_compiled(self) -> list[tuple[re.Pattern[str], str]]:
        sig = tuple((e.kind, e.hear, e.write, e.is_enabled) for e in self.entries)
        if sig == self._compiled_sig:
            return self._compiled_rules

        active = [
            e for e in self.entries
            if e.is_enabled and e.kind == "correction" and e.hear.strip()
        ]
        active.sort(key=lambda x: len(x.hear), reverse=True)

        compiled: list[tuple[re.Pattern[str], str]] = []
        for entry in active:
            hear = unicodedata.normalize("NFC", entry.hear.strip())
            pattern_str = self._build_regex_pattern(hear)
            if not pattern_str:
                continue
            try:
                rx = re.compile(pattern_str, flags=re.IGNORECASE)
                write_str = unicodedata.normalize("NFC", entry.write)
                compiled.append((rx, write_str))
            except re.error as err:
                log.warning("Invalid regex for trigger '%s': %s", hear, err)

        self._compiled_sig = sig
        self._compiled_rules = compiled
        return compiled

    def apply(self, text: str) -> tuple[str, list[CorrectionHit]]:
        """Apply active dictionary corrections to text."""
        if not text:
            return "", []

        result = unicodedata.normalize("NFC", text)
        counts: dict[str, int] = {}

        for rx, write_str in self._ensure_compiled():
            matches = list(rx.finditer(result))
            if not matches:
                continue

            counts[write_str] = counts.get(write_str, 0) + len(matches)

            def repl(match: re.Match, target: str = write_str) -> str:
                possessive = match.group(2) or ""
                return f"{target}{possessive}"

            result = rx.sub(repl, result)

        hits = [CorrectionHit(to=to, count=cnt) for to, cnt in counts.items()]
        return result, hits


DEFAULT_DICTIONARY_ENTRIES: list[DictionaryEntry] = [
    DictionaryEntry(kind="correction", hear="instaggaal", write="Instagram"),
    DictionaryEntry(kind="correction", hear="insta gaal", write="Instagram"),
    DictionaryEntry(kind="correction", hear="insta gal", write="Instagram"),
    DictionaryEntry(kind="correction", hear="insta gram", write="Instagram"),
    DictionaryEntry(kind="correction", hear="instagram", write="Instagram"),
    DictionaryEntry(kind="correction", hear="mayve", write="Mave"),
    DictionaryEntry(kind="correction", hear="maev", write="Mave"),
    DictionaryEntry(kind="correction", hear="samatha", write="Mave"),
    DictionaryEntry(kind="correction", hear="samanta", write="Mave"),
    DictionaryEntry(kind="correction", hear="what do about", write="what to do about"),
    DictionaryEntry(kind="correction", hear="whats app", write="WhatsApp"),
    DictionaryEntry(kind="correction", hear="what's app", write="WhatsApp"),
    DictionaryEntry(kind="correction", hear="you tube", write="YouTube"),
    DictionaryEntry(kind="correction", hear="tik tok", write="TikTok"),
    DictionaryEntry(kind="correction", hear="chat gpt", write="ChatGPT"),
    DictionaryEntry(kind="correction", hear="mac book", write="MacBook"),
    DictionaryEntry(kind="correction", hear="os one", write="MAVE"),
    DictionaryEntry(kind="correction", hear="os 1", write="MAVE"),
]


class WisprFlowEngine:
    """Comprehensive Wispr Flow post-processor and speech formatter."""

    def __init__(self, dictionary: DictionaryEngine | None = None):
        if dictionary is None:
            self.dictionary = DictionaryEngine(entries=list(DEFAULT_DICTIONARY_ENTRIES))
        else:
            self.dictionary = dictionary

    def strip_disfluencies(self, text: str) -> str:
        """Remove verbal fillers, um/uh, and stuttered repetitions."""
        cleaned = text
        for pattern in FILLERS:
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b([a-zA-Z]+)\s+\1\b", r"\1", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        return cleaned

    def format_numbers_and_currency(self, text: str) -> str:
        """Convert spoken dollars, percentages, and email addresses."""
        res = text
        for spoken, num in _SORTED_SPOKEN_NUMBERS:
            res = re.sub(rf"\b{re.escape(spoken)}\s+dollars?\b", f"${num}", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(\d+(?:\.\d+)?)\s+dollars?\b", r"$\1", res, flags=re.IGNORECASE)

        for spoken, num in _SORTED_SPOKEN_NUMBERS:
            res = re.sub(rf"\b{re.escape(spoken)}\s+percent\b", f"{num}%", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(\d+(?:\.\d+)?)\s+percent\b", r"\1%", res, flags=re.IGNORECASE)

        res = re.sub(
            r"\b([a-zA-Z0-9._%+-]+)\s+at\s+([a-zA-Z0-9.-]+)\s+dot\s+([a-zA-Z]{2,})\b",
            r"\1@\2.\3",
            res,
            flags=re.IGNORECASE,
        )
        return res

    def format_code_snippets(self, text: str) -> str:
        """Convert spoken programming conventions into syntax."""
        res = text

        def _to_camel(m: re.Match) -> str:
            words = m.group(1).strip().split()
            if not words:
                return ""
            return words[0].lower() + "".join(w.capitalize() for w in words[1:])

        res = re.sub(
            r"\bcamel case\s+([a-zA-Z0-9]+(?:\s+[a-zA-Z0-9]+)*?)(?=\s+(?:open|close|left|right|arrow|fat arrow|brace|bracket|\.|\,|;|\!|\?|\n)|$)",
            _to_camel,
            res,
            flags=re.IGNORECASE,
        )

        def _to_snake(m: re.Match) -> str:
            return "_".join(w.lower() for w in m.group(1).strip().split())

        res = re.sub(
            r"\bsnake case\s+([a-zA-Z0-9]+(?:\s+[a-zA-Z0-9]+)*?)(?=\s+(?:open|close|left|right|arrow|fat arrow|brace|bracket|\.|\,|;|\!|\?|\n)|$)",
            _to_snake,
            res,
            flags=re.IGNORECASE,
        )

        def _to_kebab(m: re.Match) -> str:
            return "-".join(w.lower() for w in m.group(1).strip().split())

        res = re.sub(
            r"\bkebab case\s+([a-zA-Z0-9]+(?:\s+[a-zA-Z0-9]+)*?)(?=\s+(?:open|close|left|right|arrow|fat arrow|brace|bracket|\.|\,|;|\!|\?|\n)|$)",
            _to_kebab,
            res,
            flags=re.IGNORECASE,
        )

        res = re.sub(r"\b(fat arrow|arrow function)\b", "=>", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(skinny arrow|thin arrow|arrow)\b", "->", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(open curly brace|open curly|left brace)\b", "{", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(close curly brace|close curly|right brace)\b", "}", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(open bracket|open square bracket)\b", "[", res, flags=re.IGNORECASE)
        res = re.sub(r"\b(close bracket|close square bracket)\b", "]", res, flags=re.IGNORECASE)
        return res

    def format_lists(self, text: str) -> str:
        """Format spoken list items ("first ... second ... third ...") into bullets."""
        if re.search(r"\b(first|firstly)\b.*\b(second|secondly)\b", text, flags=re.IGNORECASE):
            parts = re.split(r"\b(?:first|firstly|second|secondly|third|thirdly|fourth|fourthly|finally)\b[:,]?", text, flags=re.IGNORECASE)
            items = [p.strip().rstrip(".,") for p in parts if p.strip()]
            if len(items) >= 2:
                return "\n".join(f"- {item[0].upper() + item[1:]}" for item in items if item)
        return text

    def smart_punctuate_and_capitalize(self, text: str) -> str:
        """Fix spacing around punctuation and capitalize sentences without corrupting emails or URLs."""
        if not text:
            return ""

        protected_pattern = (
            r"https?://\S+"
            r"|www\.\S+"
            r"|\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"
            r"|\b[a-zA-Z0-9-]+\.(?:com|org|net|io|dev|ai|app|edu|gov|co)\b"
        )
        tokens: list[str] = []

        def _stash(m: re.Match) -> str:
            tokens.append(m.group(0))
            return f"__TOKEN_{len(tokens) - 1}__"

        res = re.sub(protected_pattern, _stash, text)

        res = re.sub(r"\s+([,.:;!?])", r"\1", res)
        res = re.sub(r"([,.:;!?])([a-zA-Z])", r"\1 \2", res)

        def _cap(m: re.Match) -> str:
            return m.group(1) + m.group(2).upper()

        res = re.sub(r"(^|[.!?]\s+)([a-z])", _cap, res)

        for idx, token in enumerate(tokens):
            res = res.replace(f"__TOKEN_{idx}__", token)

        if res and res[0].islower():
            res = res[0].upper() + res[1:]

        return res.strip()

    def process(
        self,
        raw_text: str,
        strip_fillers: bool = True,
        format_symbols: bool = True,
        custom_dictionary: DictionaryEngine | None = None,
    ) -> WisprResult:
        """Execute full Wispr Flow processing pipeline."""
        if not raw_text or not raw_text.strip():
            return WisprResult(text="", raw_text=raw_text)

        dict_engine = custom_dictionary or self.dictionary
        stripped_raw = raw_text.strip()

        # Command mode triggers: explicit prefix (`Command:`, `Rewrite:`, `Action:`) or explicit Mave/style ask
        command_match = re.match(
            r"^(?:(?:command|ask mave|ask samantha)\s*[:,\-]?\s*(.+)|(?:rewrite|action)\s*[:,\-]\s*(.+)|make this\s+(?:more\s+)?((?:formal|polite|professional|concise|brief|shorter|short)\b.*))$",
            stripped_raw,
            flags=re.IGNORECASE,
        )

        if command_match:
            intent = next((g for g in command_match.groups() if g is not None), "").strip()
            return WisprResult(
                text=intent,
                raw_text=raw_text,
                mode="command",
                command_intent=intent,
            )

        text = raw_text
        if strip_fillers:
            text = self.strip_disfluencies(text)
        text = self.format_numbers_and_currency(text)
        if format_symbols:
            text = self.format_code_snippets(text)
        text = self.format_lists(text)
        text, hits = dict_engine.apply(text)
        text = self.smart_punctuate_and_capitalize(text)

        return WisprResult(
            text=text,
            raw_text=raw_text,
            corrections=hits,
            mode="dictation",
        )
