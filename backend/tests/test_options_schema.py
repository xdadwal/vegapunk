from datetime import timedelta

import pytest

from vegapunk.options import OPTIONS, Options
from vegapunk.options.schema import GROUPS, Option, format_duration, parse_duration

# Every option and its default (docs/plans/2026-12-03-limits-redesign.md, "Final list").
EXPECTED = {
    "rules.restarts": 2,
    "rules.restart_window": timedelta(minutes=5),
    "rules.high_percent": 90,
    "rules.sustain": timedelta(minutes=10),
    "rules.disk_high_percent": 90,
    "investigations.cooldown": timedelta(hours=6),
    "investigations.daily_cap": 100,
    "chat.max_steps": 30,
    "chat.max_lookups": 50,
    "chat.time_limit": timedelta(minutes=5),
    "chat.max_tokens": 16384,
    "checks.max_steps": 30,
    "checks.max_lookups": 50,
    "checks.time_limit": timedelta(minutes=15),
    "checks.max_tokens": 16384,
    "fixes.max_steps": 50,
    "fixes.max_reads": 50,
    "fixes.max_actions": 15,
    "fixes.time_limit": timedelta(minutes=20),
    "fixes.tool_time_limit": timedelta(seconds=90),
    "fixes.max_tokens": 16384,
    "tools.max_chars": 16000,
    "tools.max_log_lines": 500,
    "tools.max_log_bytes": 2_000_000,
    "titles.enabled": True,
    "capture.interval": timedelta(seconds=30),
    "capture.rollup_keep": timedelta(days=30),
    "capture.finding_keep": timedelta(days=30),
    "capture.fix_keep": timedelta(days=30),
    "capture.run_keep": timedelta(days=7),
    "github.refresh_every": timedelta(hours=12),
    "web.max_searches": 5,
    "web.max_pages": 5,
    "web.max_page_chars": 12000,
    "sign_in.session_lifetime": timedelta(days=30),
}


def test_every_option_has_the_expected_default():
    assert {o.name: o.default for o in OPTIONS if o.group != "context"} == EXPECTED


def test_the_groups_are_in_the_page_order():
    assert GROUPS[:6] == ("rules", "investigations", "chat", "checks", "fixes", "tools")
    assert GROUPS[-4:] == ("capture", "github", "web", "sign_in")


def test_durations_have_no_unit():
    # The box takes 30s, 15m, 6h or 2d: no field says "seconds".
    assert [o.name for o in OPTIONS if o.type == "duration" and o.unit is not None] == []


CONTEXT = {
    "context.window": 128000,
    "context.budget": 64000,
    "context.compact_at": 0.85,
    "context.compact_to": 0.6,
    "context.pointer_min_chars": 1000,
}


def test_the_context_options_have_their_defaults():
    assert {o.name: o.default for o in OPTIONS if o.group == "context"} == CONTEXT
    assert GROUPS.index("context") == GROUPS.index("tools") + 1
    assert len(OPTIONS) == 40


def test_logpose_options_are_marked():
    marked = {}
    for g in ("chat", "checks", "fixes"):
        marked |= {
            f"{g}.max_steps": "max_iterations",
            f"{g}.max_tokens": "max_tokens",
            f"{g}.time_limit": "run_timeout",
        }
    marked |= {
        "fixes.tool_time_limit": "tool_timeout",
        "context.window": "context_window",
        "context.budget": "context_budget",
        "context.compact_at": "compaction_threshold",
        "context.compact_to": "compaction_target",
        "context.pointer_min_chars": "pointer_min_chars",
    }
    assert {o.name: o.logpose for o in OPTIONS if o.logpose} == marked


def test_check_together():
    from vegapunk.options.schema import check_together

    ok = Options.defaults().as_dict()
    assert check_together(ok) == {}
    bad = ok | {"context.compact_to": 0.85}
    message = "compact_to must be below compact_at."
    assert check_together(bad) == {"context.compact_at": message, "context.compact_to": message}
    tight = ok | {"context.window": 16384 + 2047}
    below = "Must be at least 2048 tokens below the context window (18431)."
    assert check_together(tight) == {
        "context.window": "Must be at least 2048 tokens above the largest max_tokens (16384).",
        "chat.max_tokens": below,
        "checks.max_tokens": below,
        "fixes.max_tokens": below,
    }
    assert (
        check_together(
            tight | {"chat.max_tokens": 4096, "checks.max_tokens": 4096, "fixes.max_tokens": 4096}
        )
        == {}
    )


def test_the_capture_interval_default_matches_the_environment_default():
    # Every limit is read from the options now, and EXPECTED pins its default; only the
    # environment variable's own default (checked at startup) is kept apart.
    from vegapunk.config import Settings

    interval = Options.defaults().capture.interval
    assert interval == timedelta(seconds=Settings.__dataclass_fields__["capture_interval"].default)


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
    assert o.investigations.daily_cap == 100
    assert o["investigations.daily_cap"] == 100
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
    assert o.chat.max_steps == 30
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
    codes = Option("codes", "rules", "int_list", (), "Exit codes.", 0, 255)
    assert codes.json_value((0, 1)) == [0, 1]
    assert o["chat.max_steps"].json_value(8) == 8


def test_the_tool_time_limit_hint_names_its_floor_not_a_removed_setting():
    hint = {o.name: o for o in OPTIONS}["fixes.tool_time_limit"].hint
    assert "Docker stop timeout" not in hint and "80 seconds" in hint
