"""Mave Contextual Guardian & Intelligent Writing Engine.

Replaces Grammarly, Wispr Flow text enhancement, and provides proactive
ambient intelligence:
1. Writing Enhancement: Grammar fixes, warm contractions, concise rewrites, summarization.
2. Proactive Contextual Guardian: Monitors user typing in real time; detects scheduling intents
   (e.g., "let's meet at 6 PM on Sunday"), evaluates calendar conflicts, calculates physical
   travel/traffic feasibility from prior engagements, and surfaces non-intrusive warning pills.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

log = logging.getLogger("os1.guardian")


@dataclass
class RewriteOption:
    label: str  # "clean", "concise", "warm", "assertive"
    text: str
    diff_summary: str = ""


@dataclass
class WritingAuditResult:
    original: str
    corrected: str
    has_grammar_issues: bool
    suggestions: list[RewriteOption] = field(default_factory=list)
    word_count: int = 0
    reading_time_sec: float = 0.0


@dataclass
class SchedulingIntent:
    raw_snippet: str
    time_str: str  # e.g., "18:00" or "6:00 PM"
    parsed_hour: int
    parsed_minute: int
    target_day: str  # e.g., "Sunday", "Tomorrow", "Today", or "2026-11-29"
    location: Optional[str] = None
    attendee: Optional[str] = None
    confidence: float = 0.85


@dataclass
class TravelFeasibility:
    feasible: bool
    travel_time_minutes: int
    buffer_minutes: int
    prior_event_title: str
    prior_event_location: str
    prior_event_end: str
    proposed_start: str
    traffic_level: str  # "light", "moderate", "heavy"
    warning_message: Optional[str] = None
    suggested_alternative: Optional[str] = None


@dataclass
class GuardianAlert:
    type: str  # "schedule_conflict", "traffic_warning", "grammar_nudge"
    title: str
    message: str
    speakable_phrase: str
    severity: str  # "info", "warning", "critical"
    actionable_pill: Optional[str] = None


class WritingEngine:
    """Fast, local, zero-slop writing companion replacing Grammarly."""

    CONTRACTIONS = {
        r"\bdo not\b": "don't",
        r"\bcannot\b": "can't",
        r"\bwill not\b": "won't",
        r"\bit is\b": "it's",
        r"\byou are\b": "you're",
        r"\bthey are\b": "they're",
        r"\bwe are\b": "we're",
        r"\bI am\b": "I'm",
    }

    FILLERS = [
        r"\bbasically\b",
        r"\bactually\b",
        r"\bto be honest\b",
        r"\bin my humble opinion\b",
        r"\bneedless to say\b",
        r"\bat the end of the day\b",
        r"\bkind of\b",
        r"\bsort of\b",
    ]

    COMMON_TYPOS = {
        r"\bteh\b": "the",
        r"\brecieve\b": "receive",
        r"\bseperate\b": "separate",
        r"\bdefinately\b": "definitely",
        r"\boccured\b": "occurred",
        r"\btommorow\b": "tomorrow",
        r"\buntill\b": "until",
        r"\baccomodate\b": "accommodate",
        r"\bgrammer\b": "grammar",
        r"\badress\b": "address",
        r"\bbecuase\b": "because",
        r"\bthier\b": "their",
        r"\bwich\b": "which",
        r"\bacheive\b": "achieve",
        r"\boccurence\b": "occurrence",
    }

    @classmethod
    def audit_text(cls, text: str) -> WritingAuditResult:
        """Audit text for grammatical issues, typos, and style improvements."""
        if not text or not text.strip():
            return WritingAuditResult(original="", corrected="", has_grammar_issues=False)

        corrected = text
        has_issues = False

        for typo_pat, replacement in cls.COMMON_TYPOS.items():
            if re.search(typo_pat, corrected, re.IGNORECASE):
                has_issues = True
                corrected = re.sub(typo_pat, replacement, corrected, flags=re.IGNORECASE)

        # Capitalize first letter of sentences
        sentences = re.split(r"([.!?]\s+)", corrected)
        reconstructed = []
        for s in sentences:
            if s and s[0].isalpha() and not s.startswith("http"):
                reconstructed.append(s[0].upper() + s[1:])
            else:
                reconstructed.append(s)
        corrected = "".join(reconstructed)

        words = text.split()
        word_count = len(words)
        reading_time_sec = round(word_count / 3.5, 1)  # ~210 wpm

        rewrites = [
            RewriteOption(
                label="Direct & Clean",
                text=cls._clean_fillers(corrected),
                diff_summary="Removed filler words, polished flow.",
            ),
            RewriteOption(
                label="Warm & Natural",
                text=cls._warm_tone(corrected),
                diff_summary="Applied conversational contractions and warm phrasing.",
            ),
        ]

        return WritingAuditResult(
            original=text,
            corrected=corrected,
            has_grammar_issues=has_issues or (corrected != text),
            suggestions=rewrites,
            word_count=word_count,
            reading_time_sec=reading_time_sec,
        )

    @classmethod
    def _clean_fillers(cls, text: str) -> str:
        res = text
        for pat in cls.FILLERS:
            res = re.sub(pat + r",?\s*", "", res, flags=re.IGNORECASE)
        res = re.sub(r"^\s*,\s*", "", res)
        res = re.sub(r"\s{2,}", " ", res).strip()
        if res and res[0].islower():
            res = res[0].upper() + res[1:]
        return res

    @classmethod
    def _warm_tone(cls, text: str) -> str:
        res = text.strip()
        for pat, repl in cls.CONTRACTIONS.items():
            def _sub(m: re.Match, target: str = repl) -> str:
                src = m.group(0)
                if src[0].isupper() and target[0].islower():
                    return target[0].upper() + target[1:]
                return target

            res = re.sub(pat, _sub, res, flags=re.IGNORECASE)
        if res and not res.endswith((".", "!", "?")):
            res += "."
        return res


class ContextualGuardian:
    """Proactive real-time scheduler & spatial travel guardian.

    Monitors ongoing communications and catches scheduling impossibilities,
    such as trying to be in Ocean Beach at 6:00 PM when an existing meeting in
    North Beach finishes at 5:00 PM during peak weekend traffic.
    """

    LANDMARK_COORDINATES = {
        "north beach": (37.7993, -122.4074),
        "ocean beach": (37.7594, -122.5107),
        "mission": (37.7599, -122.4148),
        "financial district": (37.7946, -122.3999),
        "soma": (37.7785, -122.4056),
        "sausalito": (37.8591, -122.4853),
        "palo alto": (37.4419, -122.1430),
        "brooklyn": (40.6782, -73.9442),
        "manhattan": (40.7831, -73.9712),
    }

    TIME_PATTERNS = [
        r"(?:at|around)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
        r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b",
    ]

    DAY_PATTERNS = [
        r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        r"\b(today|tomorrow|tonight)\b",
    ]

    LOCATION_PATTERNS = [
        r"(?:at|in)\s+([A-Z][a-zA-Z\s]+?)(?=[,\.]|\s+(?:at|on|for|with|around)|$)",
        r"(?:at|in)\s+(north beach|ocean beach|mission|soma|sausalito|palo alto)",
    ]

    NON_LOCATION_WORDS = {
        "the", "my", "our", "your", "home", "a", "an", "noon", "midnight",
        "person", "zoom", "slack", "meet", "personally", "advance",
    }

    @classmethod
    def extract_scheduling_intent(cls, text: str) -> Optional[SchedulingIntent]:
        """Detect if text contains a scheduling proposal."""
        if not text or not text.strip():
            return None
        lower = text.lower()
        schedule_keywords = (
            "meet", "dinner", "lunch", "coffee", "call", "catch up", "see you",
            "gathering", "schedule", "appointment", "drinks", "breakfast",
            "brunch", "reservation", "session",
        )
        if not any(k in lower for k in schedule_keywords):
            if not re.search(r"\b(?:at|around)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", lower):
                return None

        hour: Optional[int] = None
        minute: int = 0
        time_str: str = ""

        if re.search(r"\b(?:at|around)\s+noon\b", lower):
            hour, minute, time_str = 12, 0, "12:00 PM"
        elif re.search(r"\b(?:at|around)\s+midnight\b", lower):
            hour, minute, time_str = 0, 0, "12:00 AM"
        else:
            word_numbers = {
                "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
            }
            for word, val in word_numbers.items():
                if re.search(rf"\b(?:at|around)\s+{word}\b", lower):
                    if "pm" in lower and val < 12:
                        hour = val + 12
                    elif "am" in lower and val == 12:
                        hour = 0
                    elif "am" not in lower and val <= 7:
                        hour = val + 12
                    else:
                        hour = val
                    time_str = f"{hour % 12 or 12}:00 {'PM' if hour >= 12 else 'AM'}"
                    break

        if hour is None:
            for pat in cls.TIME_PATTERNS:
                m = re.search(pat, lower)
                if m:
                    h = int(m.group(1))
                    min_val = int(m.group(2)) if m.group(2) else 0
                    if h > 23 or min_val > 59:
                        continue
                    meridiem = m.group(3) if len(m.groups()) >= 3 else None
                    if meridiem == "pm" and h < 12:
                        h += 12
                    elif meridiem == "am" and h == 12:
                        h = 0
                    elif meridiem is None and 1 <= h <= 7:
                        h += 12
                    hour = h
                    minute = min_val
                    time_str = f"{h % 12 or 12}:{minute:02d} {'PM' if h >= 12 else 'AM'}"
                    break

        if hour is None:
            return None

        day = datetime.now().strftime("%A")
        for dpat in cls.DAY_PATTERNS:
            dm = re.search(dpat, lower)
            if dm:
                day = dm.group(1).capitalize()
                break

        location = None
        for lpat in cls.LOCATION_PATTERNS:
            lm = re.search(lpat, text, flags=re.IGNORECASE)
            if lm:
                cand = lm.group(1).strip()
                if cand.lower() not in cls.NON_LOCATION_WORDS and not cand.isdigit():
                    location = cand
                    break

        return SchedulingIntent(
            raw_snippet=text,
            time_str=time_str or f"{hour}:00",
            parsed_hour=hour,
            parsed_minute=minute,
            target_day=day,
            location=location,
        )

    @classmethod
    def calculate_distance_km(cls, loc_a: str, loc_b: str) -> float:
        """Calculate approximate distance between locations in km."""
        a = cls.LANDMARK_COORDINATES.get(loc_a.lower())
        b = cls.LANDMARK_COORDINATES.get(loc_b.lower())
        if not a or not b:
            return 8.5

        lat1, lon1 = a
        lat2, lon2 = b
        r = 6371.0
        dlat = math.radians(lat2 - lat1)
        dlon = math.radians(lon2 - lon1)
        val = (
            math.sin(dlat / 2) ** 2
            + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
        )
        val = min(1.0, max(0.0, val))
        return r * 2 * math.atan2(math.sqrt(val), math.sqrt(1 - val))

    @staticmethod
    def _day_matches(event_day: str, target_day: str) -> bool:
        ed = event_day.strip().lower()
        td = target_day.strip().lower()
        if ed == td:
            return True
        now = datetime.now()
        aliases = {
            "today": now.strftime("%A").lower(),
            "tonight": now.strftime("%A").lower(),
            "tomorrow": (now + timedelta(days=1)).strftime("%A").lower(),
        }
        return aliases.get(ed, ed) == aliases.get(td, td)

    @classmethod
    def evaluate_traffic_feasibility(
        cls,
        intent: SchedulingIntent,
        existing_calendar_events: list[dict[str, Any]],
        allow_live_routing: bool = False,
        store: Any = None,
    ) -> Optional[TravelFeasibility]:
        """Verify if the user can physically make it from an earlier event to this new meeting."""
        if not existing_calendar_events:
            return None

        proposed_minute_of_day = intent.parsed_hour * 60 + intent.parsed_minute
        dest_loc = intent.location

        best_prior: tuple[int, dict[str, Any], int] | None = None
        for event in existing_calendar_events:
            event_day = str(event.get("day", ""))
            if event_day and not cls._day_matches(event_day, intent.target_day):
                continue

            start_h, start_m = cls._parse_hhmm(str(event.get("start_time", "00:00")))
            end_h, end_m = cls._parse_hhmm(str(event.get("end_time", "17:00")))
            event_start_minute = start_h * 60 + start_m
            event_end_minute = end_h * 60 + end_m

            # Check direct overlap first
            if event_start_minute <= proposed_minute_of_day < event_end_minute:
                overlap_mins = proposed_minute_of_day - event_end_minute
                alt_min = event_end_minute + 30
                alt_h, alt_m = alt_min // 60, alt_min % 60
                alt_time = f"{alt_h % 12 or 12}:{alt_m:02d} {'PM' if alt_h >= 12 else 'AM'}"
                return TravelFeasibility(
                    feasible=False,
                    travel_time_minutes=0,
                    buffer_minutes=overlap_mins,
                    prior_event_title=event.get("title", "Existing Event"),
                    prior_event_location=event.get("location", "Calendar"),
                    prior_event_end=str(event.get("end_time", "")),
                    proposed_start=intent.time_str,
                    traffic_level="conflict",
                    warning_message=(
                        f"'{event.get('title', 'Existing Event')}' runs {event.get('start_time', '')}–"
                        f"{event.get('end_time', '')}, overlapping {intent.time_str}."
                    ),
                    suggested_alternative=alt_time,
                )

            gap_minutes = proposed_minute_of_day - event_end_minute
            if 0 <= gap_minutes <= 120:
                if best_prior is None or gap_minutes < best_prior[0]:
                    best_prior = (gap_minutes, event, event_end_minute)

        if best_prior is None:
            return None

        gap_minutes, event, event_end_minute = best_prior
        origin_loc = str(event.get("location", "")).strip()
        end_time_str = str(event.get("end_time", "17:00"))

        if dest_loc and origin_loc and dest_loc.lower() != origin_loc.lower():
            if allow_live_routing:
                from .calendar_traffic import estimate_route_travel

                route = estimate_route_travel(
                    origin_loc,
                    dest_loc,
                    day=intent.target_day,
                    hour=intent.parsed_hour,
                    store=store,
                    allow_network=True,
                )
                travel_time_min = route.traffic_adjusted_min
                traffic_level = route.traffic_level
            else:
                distance_km = cls.calculate_distance_km(origin_loc, dest_loc)
                traffic_speed_kmh = (
                    18.0 if intent.target_day.lower() in ["sunday", "friday"] and intent.parsed_hour >= 17 else 28.0
                )
                travel_time_min = math.ceil((distance_km / traffic_speed_kmh) * 60) + 10
                traffic_level = "heavy" if traffic_speed_kmh <= 20.0 else "moderate"
        else:
            travel_time_min = 0
            traffic_level = "light"

        buffer_left = gap_minutes - travel_time_min
        is_feasible = buffer_left >= 10

        warning = None
        alt_time = None
        if not is_feasible:
            suggested_min = event_end_minute + travel_time_min + 15
            alt_hour = suggested_min // 60
            alt_minute = suggested_min % 60
            alt_time = f"{alt_hour % 12 or 12}:{alt_minute:02d} {'PM' if alt_hour >= 12 else 'AM'}"
            loc_phrase = (
                f"Transit from {origin_loc} to {dest_loc} takes ~{travel_time_min} mins with {traffic_level} traffic. "
                if travel_time_min > 0
                else "Back-to-back timing leaves "
            )
            warning = (
                f"You have '{event.get('title', 'Prior Event')}' ending at {end_time_str}"
                + (f" in {origin_loc}. " if origin_loc else ". ")
                + loc_phrase
                + (f"Meeting at {intent.time_str} will leave only {buffer_left} mins buffer." if travel_time_min > 0 else f"only {buffer_left} mins buffer before {intent.time_str}.")
            )

        return TravelFeasibility(
            feasible=is_feasible,
            travel_time_minutes=travel_time_min,
            buffer_minutes=buffer_left,
            prior_event_title=event.get("title", "Prior Event"),
            prior_event_location=origin_loc or "Local",
            prior_event_end=end_time_str,
            proposed_start=intent.time_str,
            traffic_level=traffic_level,
            warning_message=warning,
            suggested_alternative=alt_time,
        )

    @classmethod
    def generate_guardian_alert(
        cls,
        text: str,
        existing_calendar_events: list[dict[str, Any]],
        allow_live_routing: bool = False,
        store: Any = None,
    ) -> Optional[GuardianAlert]:
        """Inspect typed draft and generate a non-intrusive warning alert if needed."""
        intent = cls.extract_scheduling_intent(text)
        if not intent:
            return None

        feasibility = cls.evaluate_traffic_feasibility(
            intent, existing_calendar_events, allow_live_routing=allow_live_routing, store=store
        )
        if feasibility and not feasibility.feasible:
            alt_msg = f" Suggest {feasibility.suggested_alternative}?" if feasibility.suggested_alternative else ""
            alert_type = "schedule_conflict" if feasibility.traffic_level == "conflict" else "traffic_warning"
            title = "Schedule Conflict" if alert_type == "schedule_conflict" else "Tight Travel Feasibility"
            return GuardianAlert(
                type=alert_type,
                title=title,
                message=f"{feasibility.warning_message}{alt_msg}",
                speakable_phrase=f"Suggest {feasibility.suggested_alternative}" if feasibility.suggested_alternative else "Show calendar",
                severity="warning",
                actionable_pill=feasibility.suggested_alternative,
            )

        return None

    @staticmethod
    def _parse_hhmm(time_str: str) -> tuple[int, int]:
        m = re.match(r"\s*(\d{1,2}):(\d{2})\s*(am|pm)?", time_str, re.IGNORECASE)
        if not m:
            return 17, 0
        h, minute = int(m.group(1)), int(m.group(2))
        mer = (m.group(3) or "").lower()
        if mer == "pm" and h < 12:
            h += 12
        elif mer == "am" and h == 12:
            h = 0
        return min(23, max(0, h)), min(59, max(0, minute))
