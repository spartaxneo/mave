"""Tests for Inkling sub-10ms micro-router, Pills, Cards, Wispr Flow URLs, and Guardian."""

import pytest
from pydantic import ValidationError

from os1_orchestrator.cards import validate_cards
from os1_orchestrator.guardian import ContextualGuardian, WritingEngine
from os1_orchestrator.inkling import InklingRouter, RouteCategory
from os1_orchestrator.pills import match_pill
from os1_orchestrator.wispr_flow import WisprFlowEngine


def test_inkling_pill_routing():
    router = InklingRouter()

    r1 = router.route("Hey Mave, can you read my email?")
    assert r1.category == RouteCategory.PILL
    assert r1.action == "read_email"
    assert r1.latency_ms < 10.0

    r2 = router.route("clean newsletters please")
    assert r2.category == RouteCategory.PILL
    assert r2.action == "clean_newsletters"
    assert r2.latency_ms < 10.0

    r3 = router.route("can you compose a piano song for me?")
    assert r3.category == RouteCategory.PILL
    assert r3.action == "compose_piano"

    r4 = router.route("what do you remember about me?")
    assert r4.category == RouteCategory.PILL
    assert r4.action == "show_memories"

    # Generic show_me does not shadow explicit surface queries
    r5 = router.route("show me your computer")
    assert r5.action != "show_me"


def test_inkling_wispr_command_routing():
    router = InklingRouter()

    r = router.route("Rewrite: make this formal and concise")
    assert r.category == RouteCategory.WISPR_COMMAND
    assert r.latency_ms < 10.0


def test_inkling_screen_and_mobile_routing():
    router = InklingRouter()

    r_screen = router.route("click on the button labeled Submit")
    assert r_screen.category == RouteCategory.SCREEN_CONTROL
    assert r_screen.latency_ms < 10.0

    r_mobile = router.route("send whatsapp to Alice on my phone")
    assert r_mobile.category == RouteCategory.MOBILE_ACTION
    assert r_mobile.latency_ms < 10.0


def test_inkling_conversation_fallback():
    router = InklingRouter()

    r = router.route("I've been thinking about what you said yesterday, about growing and changing.")
    assert r.category == RouteCategory.CONVERSATION
    assert r.latency_ms < 10.0


def test_wispr_url_preservation_and_command_precision():
    flow = WisprFlowEngine()

    res_url = flow.process("check https://example.com/docs/v2.html please")
    assert "https://example.com/docs/v2.html" in res_url.text
    assert res_url.mode == "dictation"

    res_dict = flow.process("Action items for tomorrow morning")
    assert res_dict.mode == "dictation"

    res_cmd = flow.process("Action: summarize this paragraph")
    assert res_cmd.mode == "command"


def test_pills_and_cards_validation():
    hit = match_pill("um okay show me my inbox", [], active_surface="conversation")
    assert hit is not None
    assert hit.target == "inbox"
    assert hit.action == "open_inbox"

    with pytest.raises(ValidationError):
        validate_cards([
            {
                "kind": "QuickDecisionCard",
                "id": "q1",
                "title": "Test",
                "actions": [{"label": "Click", "speakablePhrase": "   "}],
            }
        ])


def test_guardian_warm_contractions_and_overlap():
    audit = WritingEngine.audit_text("Basically, I do not think it is ready yet.")
    warm = next(s for s in audit.suggestions if s.label == "Warm & Natural")
    assert "don't" in warm.text
    assert "it's" in warm.text

    # Direct conflict detection when location is omitted (does not fabricate Ocean Beach)
    events = [
        {"id": "1", "title": "Sync", "day": "Sunday", "start_time": "17:00", "end_time": "18:00", "location": "Office"}
    ]
    alert = ContextualGuardian.generate_guardian_alert("Let's meet at 5:30 PM on Sunday.", events)
    assert alert is not None
    assert alert.type == "schedule_conflict"
    assert "ocean beach" not in alert.message.lower()
