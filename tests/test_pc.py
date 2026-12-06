"""Her hands on the machine: what a spoken sentence means, and what may run.

Two things are pinned here: the Hinglish/English grammar (a regression there
means the computer stops listening), and the permission model (a regression
there means it acts without being asked).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from server import pc, pcintent


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(autouse=True)
def isolated_var(tmp_path, monkeypatch):
    """Keep the audit log and the policy out of the real var/ folder."""
    var = tmp_path / "var"
    var.mkdir()
    monkeypatch.setattr(pc, "VAR", var)
    monkeypatch.setattr(pc, "AUDIT_PATH", var / "pc-audit.jsonl")
    monkeypatch.setattr(pc, "POLICY_PATH", var / "pc-policy.json")
    monkeypatch.setattr(pc, "SHOTS", var / "shots")
    pc.PENDING.clear()
    yield


# ── the grammar ───────────────────────────────────────────────────────────
CASES = [
    ("awaaz tez karo", "volume_step", {"dir": "up"}),
    ("volume dheemi karo", "volume_step", {"dir": "down"}),
    ("volume 30 percent", "volume_set", {"level": 30}),
    ("mute karo", "volume_step", {"dir": "mute"}),
    ("next song", "media", {"key": "next"}),
    ("screen 45 percent", "brightness_set", {"level": 45}),
    ("screenshot lo", "screenshot", {}),
    ("screen lock karo", "screen_lock", {}),
    ("notepad kholo", "app_open", {"name": "notepad"}),
    ("chrome band karo", "app_close", {"name": "chrome"}),
    ("battery kitni hai", "system_info", {"what": "battery"}),
    ("ram batao", "system_info", {"what": "memory"}),
    ("10 minute ka timer lagao", "timer_set", {"seconds": 600}),
    ("wifi band karo", "wifi_toggle", {"on": False}),
    ("pc restart karo", "power", {"mode": "restart"}),
    ("clipboard padho", "clipboard_read", {}),
    ("google pe weather search karo", "web_search", {"q": "weather"}),
    ("youtube.com kholo", "open_url", {"url": "youtube.com"}),
    ("uptime batao", "uptime", {}),
    ("focus mode 25 minute", "focus_mode", {"minutes": 25}),
    ("temp clean karo", "disk_cleanup", {}),
    ("note likho: kal call karna", "note_save", {"text": "kal call karna"}),
]


@pytest.mark.parametrize("phrase,action,args", CASES)
def test_spoken_phrase_maps_to_an_action(phrase, action, args):
    hit = pcintent.interpret(phrase)
    assert hit is not None, phrase
    assert hit["action"] == action, phrase
    for key, value in args.items():
        assert hit["args"][key] == value, f"{phrase} → {hit['args']}"


def test_conversation_is_left_to_the_chat():
    for phrase in ("kaise ho", "mujhe python seekhna hai", "aaj mausam kaisa hai",
                   "tum kya kar sakti ho", ""):
        assert pcintent.interpret(phrase) is None, phrase


def test_yes_and_no_are_read_the_way_people_say_them():
    for yes in ("haan", "han karo", "yes", "ok kar do", "theek hai"):
        assert pcintent.affirmative(yes), yes
    for no in ("nahi", "no", "cancel karo", "mat karo"):
        assert pcintent.negative(no), no


def test_a_question_about_the_computer_is_still_an_action():
    hit = pcintent.interpret("battery kya hai")
    assert hit and hit["action"] == "system_info"


# ── the permission model ──────────────────────────────────────────────────
def test_safe_action_runs_without_asking():
    res = run(pc.run("uptime"))
    assert res.ok, res.detail


def test_confirm_action_asks_first_and_does_nothing_on_deny():
    with pytest.raises(pc.NeedsPermission) as need:
        run(pc.run("screen_lock"))
    token = need.value.pending["id"]
    assert need.value.pending["tier"] == "confirm"
    denied = run(pc.approve(token, allow=False))
    assert denied.ok and denied.spoken.lower().startswith("theek")
    assert run(pc.approve(token, allow=True)).ok is False  # token is spent


def test_approval_expires():
    with pytest.raises(pc.NeedsPermission) as need:
        run(pc.run("screen_lock"))
    token = need.value.pending["id"]
    pc.PENDING[token]["expires"] = 0
    assert run(pc.approve(token, allow=True)).ok is False


def test_always_allow_skips_the_question_for_confirm_only():
    pc.allow_always("screen_lock", True)
    assert "screen_lock" in pc._policy()["always"]
    # still never remembered for a danger action
    pc.allow_always("power", True)
    assert "power" not in pc._policy()["always"]
    pc.allow_always("screen_lock", False)
    assert "screen_lock" not in pc._policy()["always"]


def test_every_attempt_is_audited():
    run(pc.run("uptime"))
    entries = pc.audit(5)
    assert entries and entries[0]["action"] == "uptime"
    assert entries[0]["tier"] == "safe"


def test_unknown_action_fails_cleanly():
    res = run(pc.run("format_drive"))
    assert res.ok is False and "unknown action" in res.detail


def test_catalog_is_the_full_set():
    items = pc.catalog()
    assert len(items) >= 50, len(items)
    tiers = {i["tier"] for i in items}
    assert tiers == {"safe", "confirm", "danger"}
    names = {i["name"] for i in items}
    assert {"screenshot", "app_open", "power", "ai_compare"} <= names


def test_timer_fires_and_is_listed():
    res = run(pc.run("timer_set", {"seconds": 3600, "text": "stand up"}))
    assert res.ok
    assert any(t["text"] == "stand up" for t in pc.timers())
    run(pc.run("timer_cancel", {"id": res.data["id"]}))
    assert not any(t["text"] == "stand up" for t in pc.timers())


# ── the HTTP boundary the panel talks to ──────────────────────────────────
def test_pc_routes_over_http():
    from fastapi.testclient import TestClient

    from server.app import app

    with TestClient(app) as client:
        status = client.get("/api/pc/status")
        assert status.status_code == 200
        assert status.json()["actions"] >= 50

        caps = client.get("/api/pc/capabilities").json()
        assert any(a["name"] == "screenshot" for a in caps["actions"])

        ok = client.post("/api/pc/intent", json={"text": "uptime batao"}).json()
        assert ok["matched"] and ok["result"]["ok"] is True

        asked = client.post("/api/pc/intent", json={"text": "screen lock karo"}).json()
        assert asked["pending"] and asked["needsConfirm"] is True
        denied = client.post("/api/pc/approve",
                             json={"id": asked["pending"], "allow": False}).json()
        assert denied["ok"] is True

        loose = client.post("/api/pc/intent", json={"text": "kaise ho"}).json()
        assert loose["matched"] is False


def test_audit_file_is_json_lines():
    run(pc.run("uptime"))
    lines = pc.AUDIT_PATH.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["action"] == "uptime"


def test_a_failure_is_never_spoken_as_success(monkeypatch):
    @pc.action("broken_thing", "system", "Broken", "safe")
    async def _broken() -> pc.Result:
        return pc.Result(False, "broken_thing", "amixer not found", "Awaaz tez")

    try:
        res = run(pc.run("broken_thing"))
        assert res.ok is False
        assert res.spoken.startswith("Nahi ho paya")
        assert "amixer" in res.spoken
    finally:
        pc.REGISTRY.pop("broken_thing", None)
