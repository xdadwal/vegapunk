from datetime import timedelta

import pytest

from vegapunk.options import OPTIONS, Options
from vegapunk.options.schema import Option, format_duration, parse_duration

# Today's constants in the code. Tasks 2 and 3 make the code read the options; until then
# these must match what the modules hold.
EXPECTED = {
    "chat.max_steps": 8,
    "chat.max_lookups": 12,
    "chat.time_limit": timedelta(seconds=180),
    "chat.max_tokens": 4096,
    "checks.max_steps": 10,
    "checks.max_lookups": 20,
    "checks.time_limit": timedelta(seconds=300),
    "checks.max_tokens": 4096,
    "checks.max_findings": 5,
    "checks.min_evidence_line": 12,
    "investigations.cooldown": timedelta(hours=6),
    "investigations.backoff": timedelta(minutes=30),
    "investigations.daily_cap": 20,
    "investigations.clear_after": timedelta(minutes=30),
    "investigations.review_quiet": timedelta(hours=24),
    "rules.restarts": 3,
    "rules.restart_window": timedelta(minutes=15),
    "rules.high_percent": 90,
    "rules.sustain": timedelta(minutes=10),
    "rules.coverage": 0.8,
    "rules.disk_high_percent": 90,
    "rules.disk_horizon": timedelta(hours=24),
    "rules.disk_trend_window": timedelta(hours=6),
    "rules.disk_min_history": timedelta(hours=2),
    "rules.disk_min_slope": 0.5,
    "rules.disk_min_r2": 0.8,
    "rules.clean_exit_codes": (0, 130, 137, 143),
    "fixes.max_steps": 30,
    "fixes.max_actions": 15,
    "fixes.max_reads": 20,
    "fixes.time_limit": timedelta(seconds=600),
    "fixes.tool_time_limit": timedelta(seconds=60),
    "fixes.docker_stop_timeout": timedelta(seconds=30),
    "fixes.max_tokens": 4096,
    "titles.enabled": True,
    "titles.max_tokens": 256,
    "titles.time_limit": timedelta(seconds=30),
    "tools.max_chars": 8000,
    "tools.max_log_lines": 300,
    "tools.max_log_bytes": 1_000_000,
    "tools.max_containers": 50,
    "capture.interval": timedelta(seconds=15),
    "capture.raw_keep": timedelta(hours=24),
    "capture.rollup_keep": timedelta(days=30),
    "capture.restart_keep": timedelta(days=30),
    "capture.investigation_keep": timedelta(days=7),
    "capture.finding_keep": timedelta(days=90),
    "capture.fix_keep": timedelta(days=90),
    "github.refresh_every": timedelta(hours=6),
    "github.per_tick": 10,
    "sign_in.session_lifetime": timedelta(days=30),
    "sign_in.max_failures": 5,
    "sign_in.lockout": timedelta(minutes=15),
}


def test_every_option_has_the_expected_default():
    assert {o.name: o.default for o in OPTIONS} == EXPECTED


def test_defaults_match_the_constants_in_the_code():
    from vegapunk.ai import operator, tools
    from vegapunk.auth import sessions
    from vegapunk.capture import rollup
    from vegapunk.config import Settings
    from vegapunk.fixes import execute
    from vegapunk.github import refresh
    from vegapunk.host import actions, docker
    from vegapunk.watch import investigate, rules, runner

    o = Options.defaults()
    s = timedelta(seconds=1)
    assert (o.chat.max_steps, o.chat.max_lookups) == (
        operator.MAX_ITERATIONS,
        operator.MAX_TOOL_CALLS,
    )
    assert (o.chat.time_limit / s, o.chat.max_tokens) == (operator.RUN_TIMEOUT, operator.MAX_TOKENS)
    assert o.checks.max_steps == investigate.MAX_ITERATIONS
    assert o.checks.max_lookups == investigate.MAX_TOOL_CALLS
    assert o.checks.time_limit / s == investigate.RUN_TIMEOUT
    assert o.checks.max_tokens == investigate.MAX_TOKENS
    assert o.checks.max_findings == investigate.MAX_FINDINGS
    assert o.checks.min_evidence_line == investigate.MIN_LINE
    i = o.investigations
    assert (i.cooldown, i.backoff, i.daily_cap) == (
        runner.COOLDOWN,
        runner.BACKOFF,
        runner.DAILY_CAP,
    )
    assert (i.clear_after, i.review_quiet) == (runner.CLEAR_AFTER, runner.REVIEW_QUIET)
    r = o.rules
    assert (r.restarts, r.restart_window, r.high_percent) == (
        rules.RESTARTS,
        rules.RESTART_WINDOW,
        rules.HIGH,
    )
    assert (r.sustain, r.coverage, r.disk_high_percent) == (
        rules.SUSTAIN,
        rules.COVERAGE,
        rules.DISK_HIGH,
    )
    assert (r.disk_horizon, r.disk_trend_window, r.disk_min_history) == (
        rules.DISK_HORIZON,
        rules.DISK_TREND_WINDOW,
        rules.DISK_MIN_HISTORY,
    )
    assert (r.disk_min_slope, r.disk_min_r2) == (rules.DISK_MIN_SLOPE, rules.DISK_MIN_R2)
    assert set(r.clean_exit_codes) == rules.CLEAN_EXITS
    f = o.fixes
    assert (f.max_steps, f.max_actions, f.max_reads) == (
        execute.MAX_ITERATIONS,
        execute.MAX_ACTS,
        execute.MAX_READS,
    )
    assert (f.time_limit / s, f.tool_time_limit / s) == (execute.RUN_TIMEOUT, execute.TOOL_TIMEOUT)
    assert (f.docker_stop_timeout / s, f.max_tokens) == (actions.TIMEOUT, execute.MAX_TOKENS)
    assert o.titles.max_tokens == operator.TITLE_MAX_TOKENS
    assert o.titles.time_limit / s == operator.TITLE_TIMEOUT
    assert (o.tools.max_chars, o.tools.max_log_lines, o.tools.max_containers) == (
        tools.MAX_CHARS,
        tools.MAX_LOG_LINES,
        tools.MAX_CONTAINERS,
    )
    assert o.tools.max_log_bytes == docker.MAX_LOG_BYTES
    c = o.capture
    assert c.interval / s == Settings.__dataclass_fields__["capture_interval"].default
    assert (c.raw_keep / s, c.rollup_keep / s, c.restart_keep / s) == (
        rollup.RAW_KEEP,
        rollup.ROLLUP_KEEP,
        rollup.RESTART_KEEP,
    )
    assert (c.investigation_keep / s, c.finding_keep / s, c.fix_keep / s) == (
        rollup.INVESTIGATION_KEEP,
        rollup.FINDING_KEEP,
        rollup.FIX_KEEP,
    )
    assert (o.github.refresh_every, o.github.per_tick) == (refresh.REFRESH_EVERY, refresh.PER_TICK)
    assert (o.sign_in.session_lifetime, o.sign_in.max_failures, o.sign_in.lockout) == (
        sessions.SESSION_LIFETIME,
        sessions.MAX_FAILURES,
        sessions.LOCKOUT,
    )


def test_every_option_has_a_hint_and_sane_bounds():
    names = [o.name for o in OPTIONS]
    assert len(names) == len(set(names))
    for o in OPTIONS:
        assert o.hint.strip() and o.hint.endswith("."), o.name
        assert o.coerce(o.default) == o.default, o.name
        if o.type in ("int", "float", "duration"):
            assert o.min <= o.default <= o.max, o.name


def test_only_capture_interval_comes_from_the_environment():
    assert [(o.name, o.env) for o in OPTIONS if o.env] == [
        ("capture.interval", "VEGAPUNK_CAPTURE_INTERVAL")
    ]


def test_no_option_holds_a_prompt_or_a_secret():
    for o in OPTIONS:
        assert o.type != "str", o.name
        for word in ("prompt", "key", "token", "password", "secret", "instructions"):
            assert word not in o.key or o.key == "max_tokens", o.name


def test_options_are_immutable_and_read_by_group():
    o = Options.defaults()
    assert o.investigations.daily_cap == 20
    assert o["investigations.daily_cap"] == 20
    assert o.rules.clean_exit_codes == (0, 130, 137, 143)
    with pytest.raises(AttributeError):
        o.chat = None
    with pytest.raises(AttributeError):
        o.chat.max_steps = 3
    with pytest.raises(AttributeError):
        o.nothing  # noqa: B018
    with pytest.raises(AttributeError):
        o.chat.nothing  # noqa: B018
    copy = o.as_dict()
    copy["chat.max_steps"] = 1
    with pytest.raises(TypeError):
        o._values["chat.max_steps"] = 1
    assert o == Options.defaults()
    assert o.replace({"chat.max_steps": 9}).chat.max_steps == 9
    assert o.chat.max_steps == 8
    assert "Options" in repr(o) and "chat" in repr(o.chat)


def test_options_need_every_value():
    values = Options.defaults().as_dict()
    del values["chat.max_steps"]
    with pytest.raises(ValueError):
        Options(values)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("15s", 15), ("30m", 1800), ("6h", 21600), ("30d", 2_592_000), (" 2 h ", 7200), (45, 45)],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == timedelta(seconds=seconds)


@pytest.mark.parametrize(
    "text", ["", "6", "6x", "-5s", "1.5h", "h", "١٥s", "１５s", True, 1.5, None, [], "6hh"]
)
def test_parse_duration_rejects(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0s"),
        (15, "15s"),
        (90, "90s"),
        (1800, "30m"),
        (3600, "1h"),
        (5400, "90m"),
        (86400, "1d"),
    ],
)
def test_format_duration(seconds, text):
    assert format_duration(timedelta(seconds=seconds)) == text


def _option(type_, default, **kw):
    return Option(key="x", group="g", type=type_, default=default, hint="X.", **kw)


def test_coerce_int():
    o = _option("int", 5, min=1, max=10, unit="steps")
    assert o.coerce(1) == 1 and o.coerce(10) == 10
    for bad in (0, 11, True, 2.0, "3", None):
        with pytest.raises(ValueError, match="whole number from 1 to 10"):
            o.coerce(bad)


def test_coerce_float():
    o = _option("float", 0.8, min=0.1, max=1.0)
    assert o.coerce(1) == 1.0 and isinstance(o.coerce(1), float)
    assert o.coerce(0.1) == 0.1
    for bad in (0.05, 1.01, float("nan"), float("inf"), True, "0.5"):
        with pytest.raises(ValueError, match="number from 0.1 to 1"):
            o.coerce(bad)


def test_coerce_bool():
    o = _option("bool", True)
    assert o.coerce(False) is False
    for bad in (1, "true", None):
        with pytest.raises(ValueError, match="true or false"):
            o.coerce(bad)


def test_coerce_duration():
    o = _option(
        "duration", timedelta(minutes=30), min=timedelta(seconds=10), max=timedelta(hours=1)
    )
    assert o.coerce("10s") == timedelta(seconds=10)
    assert o.coerce(3600) == timedelta(hours=1)
    assert o.coerce(timedelta(minutes=5)) == timedelta(minutes=5)
    with pytest.raises(ValueError, match="from 10s to 1h"):
        o.coerce("2h")
    with pytest.raises(ValueError, match="from 10s to 1h"):
        o.coerce(timedelta(seconds=10.5))
    with pytest.raises(ValueError, match="such as 30s, 15m, 6h or 30d"):
        o.coerce("soon")


def test_coerce_str():
    o = _option("str", "", max=5)
    assert o.coerce("héllo") == "héllo"
    with pytest.raises(ValueError, match="at most 5 characters"):
        o.coerce("toolong")
    with pytest.raises(ValueError, match="be text"):
        o.coerce(5)
    with pytest.raises(ValueError, match="be text"):
        o.coerce("\ud800")


def test_coerce_int_list():
    o = _option("int_list", (0,), min=0, max=255)
    assert o.coerce([0, 143]) == (0, 143)
    assert o.coerce(()) == ()
    for bad in ([256], [-1], [True], ["1"], 5, "0", list(range(51))):
        with pytest.raises(ValueError, match="list of up to 50 whole numbers from 0 to 255"):
            o.coerce(bad)


def test_json_value():
    o = {x.name: x for x in OPTIONS}
    assert o["investigations.cooldown"].json_value(timedelta(hours=6)) == 21600
    assert o["rules.clean_exit_codes"].json_value((0, 1)) == [0, 1]
    assert o["chat.max_steps"].json_value(8) == 8
