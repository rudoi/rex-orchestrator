"""Tests for watch_filter.py. Run: uv run --with pytest pytest scripts/tests -q"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from watch_filter import Filter  # noqa: E402

STAGE_TICK = 'CHANGE worker-f 15 🧪🔐 retry limits | stage=testing state=waiting stop=unknown(missing)'
GATE = 'CHANGE worker-b 21 ❔✋ settings page layout | stage=none state=idle stop=gate needs=orchestrator was=user "Approve the #21 plan"'
DONE = 'CHANGE worker-d 27 ❔✋ menu link order | stage=none state=idle stop=done needs=orchestrator "merged"'
QUESTION = 'CHANGE worker-f 15 ❔❓ retry limits | stage=none state=busy stop=unknown(missing)'
OFFLINE = 'CHANGE worker-d 28 ❔⛔ release script check | stage=none state=offline stop=unknown(missing)'
IDLE = 'CHANGE worker-a 10 ❔✋ date format rules | stage=none state=idle stop=unknown(missing) scrape="Esc to cancel"'


def test_stage_tick_silent():
    assert Filter().feed(STAGE_TICK) == []


def test_gate_wakes():
    assert Filter().feed(GATE) == [GATE]


def test_done_wakes():
    assert Filter().feed(DONE) == [DONE]


def test_codex_question_wakes():
    assert Filter().feed(QUESTION) == [QUESTION]


def test_busy_without_question_glyph_silent():
    assert Filter().feed(QUESTION.replace("❓", "")) == []


def test_offline_needs_three_in_a_row():
    f = Filter()
    assert f.feed(OFFLINE) == []
    assert f.feed(OFFLINE) == []
    assert f.feed(OFFLINE) == [OFFLINE]
    assert f.feed(OFFLINE) == []  # not repeated


def test_offline_resets_on_other_line():
    f = Filter()
    f.feed(OFFLINE)
    f.feed(OFFLINE)
    f.feed(OFFLINE.replace("⛔", "").replace("offline", "busy"))
    assert f.feed(OFFLINE) == []
    assert f.feed(OFFLINE) == []


def test_dedupe_consecutive_identical():
    f = Filter()
    assert f.feed(GATE) == [GATE]
    assert f.feed(GATE) == []
    assert f.feed(STAGE_TICK.replace("worker-f", "worker-b")) == []
    assert f.feed(GATE) == []  # still the same wake line for the tab
    other = GATE.replace("Approve", "Review")
    assert f.feed(other) == [other]


def test_error_line_wakes():
    f = Filter()
    line = "CHANGE worker-c 11 ❔✋ export | stage=none state=idle stop=unknown(missing) scrape=\"Error: x\""
    assert f.feed(line) == [line]
    assert f.feed("rex: error connecting") == ["rex: error connecting"]


def test_jq_parse_error_needs_three():
    f = Filter()
    e = "jq: error (at <stdin>:1): parse error: Invalid numeric literal"
    assert f.feed(e) == []
    assert f.feed(e) == []
    assert f.feed(e) == [e]


def test_idle_unknown_timeout_prints_once():
    f = Filter(idle_secs=180)
    assert f.feed(IDLE.replace("scrape", "x"), now=1000) == []
    assert f.tick(now=1100) == []
    out = f.tick(now=1185)
    assert len(out) == 1 and out[0].startswith("IDLE 185s ")
    assert f.tick(now=1400) == []


def test_idle_scrape_included():
    f = Filter(idle_secs=180)
    f.feed(IDLE, now=0)
    assert 'scrape="Esc to cancel"' in f.tick(now=200)[0]


def test_idle_cancelled_by_next_line():
    f = Filter(idle_secs=180)
    f.feed(IDLE, now=0)
    f.feed(STAGE_TICK.replace("worker-f 15", "worker-a 10").replace("🔐", "").replace("state=waiting", "state=busy"), now=60)
    assert f.tick(now=300) == []


def test_idle_timer_restarts_when_line_changes():
    f = Filter(idle_secs=180)
    f.feed(IDLE, now=0)
    f.feed(IDLE.replace("stage=none", "stage=testing"), now=150)
    assert f.tick(now=200) == []
    assert len(f.tick(now=335)) == 1


def test_cli_logs_everything_prints_wakes(tmp_path):
    p = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "watch_filter.py"), str(tmp_path)],
                       input="\n".join([STAGE_TICK, GATE, OFFLINE]) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert p.stdout.strip().splitlines() == [GATE]
    log = (tmp_path / ".tabs_last" / "ticks.log").read_text(encoding="utf-8")
    assert STAGE_TICK in log and OFFLINE in log and "WAKE " + GATE in log


def test_waiting_without_stop_wakes_after_wait_secs():
    f = Filter(idle_secs=180, wait_secs=90)
    line = "CHANGE worker-e 29 📝🔐 log rotation | stage=plan state=waiting stop=unknown(missing)"
    assert f.feed(line, now=0) == []
    assert f.tick(now=60) == []
    out = f.tick(now=95)
    assert len(out) == 1 and out[0].startswith("WAITING 95s")
    assert f.tick(now=200) == []


def test_waiting_cleared_by_next_state():
    f = Filter(idle_secs=180, wait_secs=90)
    f.feed("CHANGE worker-e 29 📝🔐 x | stage=plan state=waiting stop=unknown(missing)", now=0)
    f.feed("CHANGE worker-e 29 📝 x | stage=plan state=busy stop=unknown(missing)", now=30)
    assert f.tick(now=120) == []


def test_short_busy_blip_keeps_idle_clock():
    f = Filter(idle_secs=600)
    idle = "CHANGE project 26 🔨4/5✋ cache layer | stage=implementing state=idle stop=unknown(missing)"
    busy = "CHANGE project 26 🔨4/5 cache layer | stage=implementing state=busy"
    f.feed(idle, now=0)
    for t in (200, 400):  # 80 s blips, like the 12/13 recap flicker
        f.feed(busy, now=t)
        f.feed(idle, now=t + 80)
    out = f.tick(now=610)
    assert out and out[0].startswith("IDLE 610s")


def test_long_busy_stretch_resets_idle_clock():
    f = Filter(idle_secs=600)
    idle = "CHANGE project 26 🔨4/5✋ cache layer | stage=implementing state=idle stop=unknown(missing)"
    busy = "CHANGE project 26 🔨4/5 cache layer | stage=implementing state=busy"
    f.feed(idle, now=0)
    f.feed(busy, now=100)
    f.feed(idle, now=400)  # 300 s of real work
    assert f.tick(now=700) == []
    assert f.tick(now=1001)


def test_seed_rearms_stopped_and_idle_tabs(tmp_path):
    import os
    (tmp_path / "project").write_text("project 26 🔨4/5✋ cache layer", encoding="utf-8")
    (tmp_path / "worker-b").write_text("worker-b 30 🔍✋ search", encoding="utf-8")
    (tmp_path / "worker-b.stopfrag").write_text("stop=gate needs=user", encoding="utf-8")
    (tmp_path / "worker-a").write_text("worker-a 31 🔨 cache", encoding="utf-8")
    for n in ("project", "worker-b", "worker-a"):
        os.utime(tmp_path / n, (1000, 1000))
    f = Filter(idle_secs=600)
    f.seed_from(str(tmp_path), now=1000)
    out = " ".join(f.tick(now=1001))
    assert "worker-b" in out and "stopped before restart" in out
    assert "project" not in out
    out = " ".join(f.tick(now=1601))
    assert "project" in out and "worker-a" not in out


def test_seed_skips_state_already_reported(tmp_path):
    import watch_filter as wf
    last = tmp_path / ".tabs_last"
    last.mkdir()
    (last / "worker-a").write_text("worker-a 7 🔨2/4✋ parser", encoding="utf-8")
    (last / "worker-a.stopfrag").write_text('stop=question needs=user "Keep it?"', encoding="utf-8")
    line = "CHANGE worker-a 7 🔨2/4✋ parser | stage=implementing state=idle stop=question needs=user"
    wf.mark_reported(str(last), "IDLE 700s " + line)
    f = wf.Filter()
    f.seed_from(str(last))
    assert f.tick(now=10**10) == []
    # a new stop in the same tab is reported after a restart
    (last / "worker-a.stopfrag").write_text('stop=blocked needs=orchestrator "Build failed"', encoding="utf-8")
    f = wf.Filter()
    f.seed_from(str(last))
    assert len(f.tick(now=10**10)) == 1
