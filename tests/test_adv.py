"""Fifty advanced capabilities: each one does what its card promises.

Every capability in the registry has a case here, so a new card cannot ship
without an assertion behind it, and a renamed field cannot drift away from the
panel's contract. The last block pins the guard rails: bad input is refused in
words, an unknown name is a KeyError, and file work cannot leave the project.
"""
from __future__ import annotations

import base64
import hashlib
import json

import pytest

from server import advanced


def run(name, **args):
    return advanced.run(name, args)["result"]


# ── text ──────────────────────────────────────────────────────────────────
def test_tldr_keeps_the_sentences_that_carry_the_words():
    text = ("Memory is stored in sqlite. The panel reads state from the API. "
            "Memory is written by the chat loop. A short aside about lunch.")
    out = run("tldr", text=text, max_sentences=2)
    assert out["kept"] == 2 and out["of"] == 4
    assert "Memory" in out["summary"]


def test_tldr_returns_everything_when_it_already_fits():
    out = run("tldr", text="One. Two.", max_sentences=5)
    assert out["summary"] == "One. Two."


def test_keywords_rank_by_frequency():
    out = run("keywords", text="alpha beta alpha gamma alpha beta", limit=3)
    assert out["keywords"][0] == {"word": "alpha", "count": 3}
    assert out["total_terms"] == 3


def test_reading_time_counts_words_and_speaking():
    out = run("reading_time", text=" ".join(["word"] * 200), wpm=200)
    assert out["words"] == 200
    assert out["read_minutes"] == 1.0
    assert out["speak_minutes"] > out["read_minutes"]


def test_sentences_split_on_all_three_marks():
    out = run("sentences", text="One. Two! Three?")
    assert out["count"] == 3


def test_text_diff_counts_added_and_removed_lines():
    out = run("text_diff", a="alpha\nbeta", b="alpha\ngamma")
    assert out["added"] == 1 and out["removed"] == 1
    assert 0 < out["similarity"] < 1


def test_readability_grades_a_simple_line_as_plain():
    out = run("readability", text="The cat sat on the mat. The dog ran far.")
    assert out["score"] > 60
    assert out["grade"] in {"plain", "easy"}


def test_slugify_makes_a_url_safe_name():
    assert run("slugify", text="Hello, World — ELLA!")["slug"] == "hello-world-ella"


def test_slugify_refuses_text_with_nothing_usable():
    with pytest.raises(ValueError):
        run("slugify", text="हिन्दी")


def test_redact_hides_email_phone_and_token():
    out = run("redact", text="mail a@b.co or call 9876543210 key ghp_abcdefghijklmno")
    assert out["found"]["email"] == 1
    assert out["found"]["phone"] == 1
    assert out["found"]["token"] == 1
    assert "[email]" in out["redacted"] and "a@b.co" not in out["redacted"]


def test_sentiment_reads_english_and_hinglish():
    assert run("sentiment", text="thanks yaar, great and acha")["label"] == "positive"
    assert run("sentiment", text="kharab bura error")["label"] == "negative"
    assert run("sentiment", text="the table has four legs")["label"] == "neutral"


def test_detect_language_separates_scripts_and_hinglish():
    assert run("detect_language", text="नमस्ते दुनिया")["language"] == "hi"
    assert run("detect_language", text="yaar kya kar rahe ho")["language"] == "hi-Latn"
    assert run("detect_language", text="hello there friend")["language"] == "en"


def test_title_case_leaves_small_words_alone():
    assert run("title_case", text="the quick brown fox")["title"] == "The Quick Brown Fox"


# ── code & structured data ────────────────────────────────────────────────
def test_json_query_walks_objects_and_lists():
    data = {"a": {"b": [10, 20]}}
    assert run("json_query", data=data, path="a.b[1]")["value"] == 20


def test_json_query_says_which_key_is_missing():
    with pytest.raises(ValueError, match="no key 'nope'"):
        run("json_query", data={"a": 1}, path="nope")


def test_json_pretty_reports_the_position_of_a_break():
    good = run("json_pretty", text='{"a":1}')
    assert good["ok"] and "\n" in good["pretty"]
    bad = run("json_pretty", text='{"a":}')
    assert bad["ok"] is False and "line 1" in bad["error"]


def test_regex_test_returns_matches_and_groups():
    out = run("regex_test", pattern=r"(\d+)", text="a1 b22")
    assert out["count"] == 2
    assert out["matches"][1]["groups"] == ["22"]


def test_regex_test_refuses_a_broken_pattern():
    with pytest.raises(ValueError, match="does not compile"):
        run("regex_test", pattern="(", text="x")


def test_cron_explain_puts_a_line_into_words():
    out = run("cron_explain", expr="*/5 * * * *")
    assert out["explain"].startswith("every 5 minutes")


def test_cron_next_finds_the_real_times():
    out = advanced.run("cron_next", {"expr": "0 3 * * *", "count": 2, "from": "2026-12-05T00:00"})["result"]
    assert out["next"] == ["2026-12-05T03:00", "2026-12-06T03:00"]


def test_cron_next_understands_weekday_lists():
    out = advanced.run("cron_next", {"expr": "30 9 * * 1", "count": 1, "from": "2026-12-05T00:00"})["result"]
    assert out["next"] == ["2026-12-07T09:30"]


def test_cron_accepts_the_six_field_form_with_seconds():
    out = advanced.run("cron_next", {"expr": "15,45 * * * * *", "count": 3,
                                     "from": "2026-12-05T00:00"})["result"]
    assert out["next"] == ["2026-12-05T00:00:15", "2026-12-05T00:00:45", "2026-12-05T00:01:15"]
    explained = advanced.run("cron_explain", {"expr": "15,45 * * * * *"})["result"]
    assert explained["seconds"] is True
    assert explained["fields"]["second"] == "15,45"


def test_cron_refuses_a_line_of_the_wrong_length():
    with pytest.raises(ValueError, match="5 fields"):
        advanced.run("cron_next", {"expr": "* * * *"})


def test_b64_round_trips_and_refuses_junk():
    assert run("b64", action="encode", text="hi")["result"] == "aGk="
    assert run("b64", action="decode", text="aGk=")["result"] == "hi"
    with pytest.raises(ValueError):
        run("b64", action="nope", text="hi")


def test_url_codec_round_trips():
    encoded = run("url_codec", action="encode", text="a b&c")["result"]
    assert encoded == "a%20b%26c"
    assert run("url_codec", action="decode", text=encoded)["result"] == "a b&c"


def test_jwt_decode_reads_claims_without_trusting_them():
    def chunk(payload):
        raw = json.dumps(payload).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    token = f"{chunk({'alg': 'HS256'})}.{chunk({'sub': 'inam', 'exp': 4102444800})}.sig"
    out = run("jwt_decode", token=token)
    assert out["claims"]["sub"] == "inam"
    assert out["signed"] is True
    assert "not verified" in out["note"]


def test_digest_matches_a_known_sha256():
    out = run("digest", text="abc")
    assert out["hex"] == hashlib.sha256(b"abc").hexdigest()


def test_uuid_new_gives_that_many_distinct_ids():
    ids = run("uuid_new", count=5)["ids"]
    assert len(ids) == 5 and len(set(ids)) == 5


def test_password_strength_separates_weak_from_strong():
    weak = run("password_strength", password="password")
    strong = run("password_strength", password="Tr0ub4dor&3xyzQ!")
    assert weak["label"] in {"weak", "fair"}
    assert strong["entropy_bits"] > weak["entropy_bits"]
    assert "password" in weak["weak_patterns"]


def test_password_make_meets_its_own_rules():
    out = run("password_make", length=24)
    pw = out["password"]
    assert len(pw) == 24
    assert any(c.islower() for c in pw) and any(c.isupper() for c in pw)
    assert any(c.isdigit() for c in pw) and any(not c.isalnum() for c in pw)


def test_md_toc_builds_nested_links():
    out = run("md_toc", text="# Alpha\n## Beta run")
    assert "- [Alpha](#alpha)" in out["toc"]
    assert "  - [Beta run](#beta-run)" in out["toc"]


# ── time, money, numbers ──────────────────────────────────────────────────
def test_date_diff_reports_days_and_units():
    out = run("date_diff", a="2026-01-01", b="2026-01-31")
    assert out["days"] == 30 and out["direction"] == "after"
    assert run("date_diff", a="2026-01-01", b="2026-01-08", unit="weeks")["value"] == 1.0


def test_business_days_skip_the_weekend_and_holidays():
    out = run("business_days", a="2026-01-01", b="2026-01-08")
    assert out["business_days"] == 5
    with_holiday = run("business_days", a="2026-01-01", b="2026-01-08", holidays=["2026-01-05"])
    assert with_holiday["business_days"] == 4


def test_tz_convert_moves_the_clock():
    out = run("tz_convert", value="2026-12-05T07:00", **{"from": "UTC"}, to="Asia/Karachi")
    assert out["in"] == "2026-12-05T12:00+05:00"
    assert out["zone"] == "Asia/Karachi"


def test_tz_convert_refuses_an_unknown_zone():
    with pytest.raises(ValueError, match="unknown time zone"):
        run("tz_convert", to="Mars/Olympus")


def test_duration_human_reads_naturally():
    assert run("duration_human", seconds=3661)["human"] == "1h 1m 1s"
    assert run("duration_human", seconds=0)["human"] == "0s"


def test_unit_convert_handles_length_and_temperature():
    assert run("unit_convert", value=1, **{"from": "km"}, to="m")["value"] == 1000
    assert run("unit_convert", value=100, **{"from": "c"}, to="f")["value"] == 212


def test_percent_change_gives_sign_and_direction():
    out = run("percent_change", before=100, after=150)
    assert out["percent"] == 50 and out["direction"] == "up"


def test_compound_grows_a_sum():
    assert run("compound", principal=1000, rate=10, years=2)["final"] == 1210.0


def test_emi_matches_the_standard_formula():
    out = run("emi", principal=100000, annual_rate=12, months=12)
    assert out["monthly"] == pytest.approx(8884.88, abs=0.01)
    assert out["interest"] == pytest.approx(6618.55, abs=0.05)


def test_bill_split_adds_the_tip():
    out = run("bill_split", total=1000, people=4, tip_pct=10)
    assert out["per_person"] == 275.0 and out["tip"] == 100.0


def test_stats_and_percentile_describe_a_list():
    out = run("stats", values=[1, 2, 3, 4])
    assert out["mean"] == 2.5 and out["median"] == 2.5 and out["n"] == 4
    assert run("percentile", values=[1, 2, 3, 4], p=50)["value"] == 2.5


def test_histogram_keeps_every_value():
    out = run("histogram", values=[1, 1, 1, 2, 3, 3], bins=2)
    assert sum(b["count"] for b in out["bins"]) == 6


# ── files ─────────────────────────────────────────────────────────────────
def test_csv_to_json_reads_rows():
    out = run("csv_to_json", text="a,b\n1,2\n3,4")
    assert out["count"] == 2 and out["columns"] == ["a", "b"]


def test_csv_stats_means_the_numeric_column():
    out = run("csv_stats", text="amount,label\n10,x\n20,y")
    assert out["columns"]["amount"]["mean"] == 15.0
    assert out["columns"]["label"]["unique"] == 2


def test_disk_usage_walks_the_project_folder():
    out = run("disk_usage", path="server")
    assert out["files"] >= 5 and out["bytes"] > 0
    assert any(item["ext"] == ".py" for item in out["by_type"])


def test_large_files_lists_the_biggest_first():
    out = run("large_files", path="server", limit=3)
    assert out["scanned"] >= 5
    sizes = [f["mb"] for f in out["files"]]
    assert sizes == sorted(sizes, reverse=True)


def test_dup_files_finds_identical_copies():
    import shutil
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.mkdtemp(prefix="adv-dup-", dir=advanced.VAR))
    try:
        (folder / "one.txt").write_text("same content here, long enough to pass the floor")
        (folder / "two.txt").write_text("same content here, long enough to pass the floor")
        out = run("dup_files", path=str(folder), min_kb=0)
        assert out["count"] == 1
        assert sorted(p.split("/")[-1] for p in out["groups"][0]["files"]) == ["one.txt", "two.txt"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_secret_scan_finds_a_token_and_leaves_clean_text_alone():
    dirty = run("secret_scan", text="token ghp_abcdefghijklmnopqrstuvwx")
    assert dirty["clean"] is False and dirty["hits"][0]["kind"] == "github_token"
    assert "ghp_" not in dirty["hits"][0]["preview"]
    assert run("secret_scan", text="nothing to see here")["clean"] is True


# ── safety & operations ───────────────────────────────────────────────────
def test_url_safety_flags_local_and_metadata_urls():
    local = run("url_safety", url="http://127.0.0.1:3000/app")
    assert local["verdict"] == "caution" and "this machine only" in local["risky"]
    meta = run("url_safety", url="http://169.254.169.254/latest/meta-data")
    assert meta["verdict"] == "block"
    assert run("url_safety", url="https://example.com/page")["verdict"] == "fine"


def test_rate_limit_plan_paces_and_backs_off():
    out = run("rate_limit_plan", rps=2, burst=4, retries=3)
    assert out["interval_seconds"] == 0.5
    assert out["backoff_seconds"] == [0.5, 1.0, 2.0]


def test_health_score_turns_signals_into_one_verdict():
    assert run("health_score")["score"] == 100.0
    assert run("health_score")["verdict"] == "healthy"
    busy = run("health_score", cpu=100, mem=90, error_rate=20, latency_ms=900, queue=80)
    assert busy["verdict"] in {"degraded", "critical"}
    assert run("health_score", cpu=100)["worst_signal"] == "cpu"


def test_checksum_tree_hashes_files_and_is_stable():
    first = run("checksum_tree", path="server")
    second = run("checksum_tree", path="server")
    assert first["files"] >= 5
    assert first["root_hash"] == second["root_hash"]


# ── planning ──────────────────────────────────────────────────────────────
def test_pomodoro_fits_blocks_into_the_session():
    out = run("pomodoro", total_minutes=60, focus=25, break_=5)
    assert out["count"] == 2 and out["focus_minutes"] == 50
    assert out["leftover"] == 0


def test_agenda_gives_every_point_a_slice():
    out = run("agenda", items="release\nhiring", minutes=20)
    assert out["per_item"] == 9 and out["total"] == 20
    assert out["agenda"][0].startswith("1. release")


def test_checklist_reports_what_is_left():
    out = run("checklist", text="- [x] shipped\n- [ ] tested")
    assert out["progress"] == 0.5 and out["next"] == "tested"


def test_eisenhower_sorts_into_four_buckets():
    out = run("eisenhower", tasks=[
        {"title": "outage", "urgent": True, "important": True},
        {"title": "roadmap", "urgent": False, "important": True},
        {"title": "email", "urgent": True, "important": False},
        {"title": "news", "urgent": False, "important": False},
    ])
    assert out["buckets"]["do now"] == ["outage"]
    assert out["buckets"]["schedule"] == ["roadmap"]
    assert out["buckets"]["delegate"] == ["email"]
    assert out["buckets"]["drop"] == ["news"]


def test_pert_gives_expected_value_and_range():
    out = run("pert", optimistic=1, likely=2, pessimistic=9)
    assert out["expected"] == 3.0 and out["stdev"] == pytest.approx(1.33, abs=0.01)
    with pytest.raises(ValueError):
        run("pert", optimistic=9, likely=2, pessimistic=1)


# ── the registry contract ─────────────────────────────────────────────────
def test_the_panel_gets_fifty_capabilities_in_six_groups():
    assert len(advanced.CAPS) >= 50
    groups = advanced.by_group()
    assert set(groups) == {"text", "code", "time", "files", "ops", "plan"}
    assert sum(len(v) for v in groups.values()) == len(advanced.CAPS)


def test_every_card_names_itself_and_its_input():
    for entry in advanced.catalog():
        assert entry["title"] and entry["args"].startswith("{")
        assert entry["group"] in {"text", "code", "time", "files", "ops", "plan"}
        assert callable(advanced.CAPS[entry["name"]]["fn"])


def test_an_unknown_capability_is_a_keyerror():
    with pytest.raises(KeyError):
        advanced.run("make_coffee", {})


def test_bad_arguments_are_refused_in_words():
    with pytest.raises(ValueError, match="'text'"):
        advanced.run("tldr", {})
    with pytest.raises(ValueError, match="'values'"):
        advanced.run("stats", {"values": []})


def test_file_work_cannot_leave_the_project():
    with pytest.raises(ValueError, match="outside the project"):
        advanced.run("disk_usage", {"path": "/etc"})


def test_running_a_capability_reports_its_own_timing():
    out = advanced.run("digest", {"text": "x"})
    assert out["ok"] is True and out["cap"] == "digest" and out["ms"] >= 0


# ── the HTTP boundary the panel talks to ──────────────────────────────────
def test_adv_routes_over_http(monkeypatch):
    from fastapi.testclient import TestClient

    from server import security
    from server.app import app

    monkeypatch.setattr(security, "MODE", "off")
    with TestClient(app) as client:
        catalog = client.get("/api/adv").json()
        assert catalog["count"] >= 50
        assert any(c["name"] == "emi" for c in catalog["capabilities"])

        ok = client.post("/api/adv/emi", json={"args": {"principal": 1000, "annual_rate": 12, "months": 10}})
        assert ok.status_code == 200 and ok.json()["result"]["monthly"] > 0

        assert client.post("/api/adv/nope", json={"args": {}}).status_code == 404
        assert client.post("/api/adv/tldr", json={"args": {}}).status_code == 400


def test_the_model_gets_the_utilities_as_a_read_only_tool():
    import asyncio

    from server import toolcall

    entry = toolcall.BY_NAME["adv"]
    assert entry["side_effect"] is False and entry["scope"] == "read"
    out = asyncio.run(toolcall.execute(None, "adv", {"name": "digest", "args": {"text": "abc"}}))
    assert out["result"]["hex"].startswith("ba7816bf")
    refused = asyncio.run(toolcall.execute(None, "adv", {"name": "make_coffee", "args": {}}))
    assert "unknown utility" in refused["result"]


def test_the_panel_is_loaded_by_the_app():
    from pathlib import Path

    html = (Path(advanced.ROOT) / "index.html").read_text()
    assert '<script src="js/advanced.js"></script>' in html
    script = (Path(advanced.ROOT) / "js" / "advanced.js").read_text()
    assert "/api/adv" in script and "ELLA.adv" in script
