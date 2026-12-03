import os
import stat
import threading
from datetime import timedelta

import pytest

from vegapunk.options import InvalidOptions, Options, OptionStore, StaleFile
from vegapunk.options.store import BrokenFile


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def path(tmp_path):
    return tmp_path / "vegapunk.toml"


@pytest.fixture
def clock():
    return Clock()


def make(path, clock, env=None):
    return OptionStore(path, env={} if env is None else env, clock=clock)


def hand_edit(path, text):
    """Write the file as a person would, and move its mtime so the change is always seen."""
    before = path.stat().st_mtime_ns if path.exists() else 0
    path.write_text(text)
    os.utime(path, ns=(before + 5_000_000_000, before + 5_000_000_000))


def test_creates_the_file_with_every_default_commented(path, clock):
    store = make(path, clock)
    assert path.exists()
    assert store.current() == Options.defaults()
    assert "\n# daily_cap = 100\n" in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    s = store.status()
    assert s["path"] == str(path)
    assert s["mtime"] == path.stat().st_mtime_ns
    st = path.stat()
    assert s["version"] == f"{st.st_mtime_ns}-{st.st_size}-{st.st_ino}"
    assert (s["error"], s["warnings"], s["locked"]) == (None, [], [])
    daily = next(o for o in s["options"] if o["key"] == "investigations.daily_cap")
    assert daily["value"] == 100 and daily["default"] == 100 and daily["locked"] is False
    assert daily["min"] == 0 and daily["max"] == 500 and daily["hint"]
    cooldown = next(o for o in s["options"] if o["key"] == "investigations.cooldown")
    assert (cooldown["value"], cooldown["type"], cooldown["unit"]) == (21600, "duration", None)


def test_a_missing_file_is_rewritten_and_logged_once(path, clock, caplog):
    store = make(path, clock)
    path.unlink()
    with caplog.at_level("INFO", logger="vegapunk.options.store"):
        clock.now += 10
        store.status()
        clock.now += 10
        store.status()
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs.count("vegapunk.toml was missing; wrote one with the defaults.") == 1
    assert path.exists()


def test_reads_an_existing_file(path, clock):
    path.write_text('[investigations]\ndaily_cap = 0\ncooldown = "1h"\n')
    o = make(path, clock).current()
    assert o.investigations.daily_cap == 0
    assert o.investigations.cooldown == timedelta(hours=1)
    assert o.chat.max_steps == 30


def test_reloads_after_the_file_changes_but_checks_at_most_every_two_seconds(path, clock):
    store = make(path, clock)
    hand_edit(path, "[chat]\nmax_steps = 3\n")
    clock.now += 1.9
    assert store.current().chat.max_steps == 30
    clock.now += 0.2
    assert store.current().chat.max_steps == 3


def test_an_unchanged_file_is_not_read_again(path, clock, monkeypatch):
    store = make(path, clock)
    from vegapunk.options import store as module

    calls = []
    monkeypatch.setattr(module, "read", lambda *a, **k: calls.append(1))
    clock.now += 10
    assert store.current() == Options.defaults()
    assert calls == []


def test_bad_toml_keeps_the_last_good_values_and_names_the_line(path, clock):
    store = make(path, clock)
    hand_edit(path, "[chat]\nmax_steps = 4\n")
    clock.now += 3
    assert store.current().chat.max_steps == 4
    hand_edit(path, "[chat]\nmax_steps = 5\nmax_lookups = \n")
    clock.now += 3
    assert store.current().chat.max_steps == 4
    error = store.status()["error"]
    assert error.startswith("Line 3, column")
    hand_edit(path, "[chat]\nmax_steps = 6\n")
    clock.now += 3
    assert store.current().chat.max_steps == 6
    assert store.status()["error"] is None


@pytest.mark.parametrize(
    "text",
    [
        '[investigations]\ndaily_cap = "lots"\n',
        "[investigations]\ndaily_cap = 501\n",
        "[rules]\nhigh_percent = 0\n",
        '[chat]\ntime_limit = "1s"\n',
        "[titles]\nenabled = 1\n",
    ],
)
def test_a_wrong_value_in_the_file_keeps_the_defaults(path, clock, text):
    path.write_text(text)
    store = make(path, clock)
    assert store.current() == Options.defaults()
    assert store.status()["error"].startswith("Line 2: ")


def test_bounds_themselves_are_accepted(path, clock):
    path.write_text(
        '[investigations]\ndaily_cap = 0\n[rules]\nhigh_percent = 100\n[chat]\ntime_limit = "10s"\n'
    )
    o = make(path, clock).current()
    assert (o.investigations.daily_cap, o.rules.high_percent) == (0, 100)
    assert o.chat.time_limit == timedelta(seconds=10)


def test_unknown_keys_are_warned_and_kept_on_save(path, clock):
    path.write_text("[chat]\nmystery = 'kept'\n\n[future]\nthing = [1, 2]\n")
    store = make(path, clock)
    assert store.status()["warnings"] == [
        "Line 2: chat.mystery isn't a Vegapunk setting. It is kept but not used.",
        "Line 4: future isn't a Vegapunk setting. It is kept but not used.",
    ]
    store.save({"chat.max_steps": 7}, store.status()["version"])
    text = path.read_text()
    assert 'mystery = "kept"' in text and "[future]" in text and "thing = [1, 2]" in text
    assert text.index("mystery") < text.index("[future]")
    assert store.current().chat.max_steps == 7
    assert len(store.status()["warnings"]) == 2


def test_a_removed_option_in_the_file_is_kept_and_reported(path, clock):
    """Options that became fixed values in the code still load from an old file: each is a
    warning, kept on save, and its value is not used."""
    path.write_text(
        '[fixes]\nverify_window = "5m"\n\n[rules]\ndisk_horizon = "2d"\n\n[chat]\nmax_steps = 9\n'
    )
    store = make(path, clock)
    status = store.status()
    assert status["error"] is None
    assert store.current().chat.max_steps == 9
    assert status["warnings"] == [
        "Line 2: fixes.verify_window isn't a Vegapunk setting. It is kept but not used.",
        "Line 5: rules.disk_horizon isn't a Vegapunk setting. It is kept but not used.",
    ]
    store.save({"chat.max_steps": 10}, status["version"])
    text = path.read_text()
    assert 'verify_window = "5m"' in text and 'disk_horizon = "2d"' in text
    assert store.current().chat.max_steps == 10


def test_save_writes_only_the_values_that_differ(path, clock):
    store = make(path, clock)
    new = store.save(
        {"investigations.daily_cap": 5, "investigations.cooldown": "2h", "rules.high_percent": 100},
        store.status()["version"],
    )
    assert new.investigations.daily_cap == 5
    assert new.investigations.cooldown == timedelta(hours=2)
    assert new.rules.high_percent == 100
    assert store.current() == new
    text = path.read_text()
    assert "\ndaily_cap = 5\n" in text and '\ncooldown = "2h"\n' in text
    assert "\nhigh_percent = 100\n" in text
    # back to the default: commented out again
    store.save({"investigations.daily_cap": 100}, store.status()["version"])
    text = path.read_text()
    assert "\n# daily_cap = 100\n" in text and "\ndaily_cap" not in text
    assert '\ncooldown = "2h"\n' in text


def test_save_rejects_wrong_values_and_writes_nothing(path, clock):
    store = make(path, clock)
    before = path.read_text()
    with pytest.raises(InvalidOptions) as e:
        store.save(
            {
                "investigations.daily_cap": -1,
                "rules.high_percent": "most",
                "chat.max_steps": True,
                "chat.nothing": 1,
                "investigations.cooldown": "soon",
            },
            store.status()["version"],
        )
    assert set(e.value.errors) == {
        "investigations.daily_cap",
        "rules.high_percent",
        "chat.max_steps",
        "chat.nothing",
        "investigations.cooldown",
    }
    assert e.value.errors["investigations.daily_cap"] == "Must be a whole number from 0 to 500."
    assert e.value.errors["chat.nothing"] == "There is no such setting."
    assert path.read_text() == before


def test_a_stale_save_is_refused(path, clock):
    store = make(path, clock)
    opened = store.status()["version"]
    hand_edit(path, "[chat]\nmax_steps = 3\n")
    with pytest.raises(StaleFile) as e:
        store.save({"chat.max_lookups": 4}, opened)
    assert str(e.value) == "The settings file changed since you opened this page. Reload to see it."
    assert path.read_text() == "[chat]\nmax_steps = 3\n"
    # the refused save still noticed the change
    assert store.current().chat.max_steps == 3
    store.save({"chat.max_lookups": 4}, store.status()["version"])
    assert (store.current().chat.max_steps, store.current().chat.max_lookups) == (3, 4)


def test_save_without_a_version_skips_the_check(path, clock):
    store = make(path, clock)
    hand_edit(path, "[chat]\nmax_steps = 3\n")
    o = store.save({"chat.max_lookups": 4}, None)
    assert (o.chat.max_steps, o.chat.max_lookups) == (3, 4)


def test_save_is_refused_while_the_file_is_broken_until_overwritten(path, clock):
    store = make(path, clock)
    store.save({"chat.max_steps": 4}, store.status()["version"])
    hand_edit(path, "[chat\n")
    with pytest.raises(BrokenFile) as e:
        store.save({"chat.max_lookups": 4}, store.status()["version"])
    assert isinstance(e.value, StaleFile)
    assert "Line 1" in str(e.value)
    assert path.read_text() == "[chat\n"
    o = store.overwrite()
    assert o.chat.max_steps == 4
    assert store.status()["error"] is None
    assert "\nmax_steps = 4\n" in path.read_text()


def test_overwrite_keeps_unknown_keys_of_the_last_good_file(path, clock):
    path.write_text("[chat]\nmystery = 1\n")
    store = make(path, clock)
    hand_edit(path, "nonsense")
    clock.now += 3
    store.current()
    store.overwrite()
    assert "mystery = 1" in path.read_text()


def test_environment_wins_and_locks_capture_interval(path, clock):
    path.write_text('[capture]\ninterval = "1m"\n')
    store = make(path, clock, env={"VEGAPUNK_CAPTURE_INTERVAL": "5"})
    assert store.current().capture.interval == timedelta(seconds=5)
    s = store.status()
    assert s["locked"] == ["capture.interval"]
    interval = next(o for o in s["options"] if o["key"] == "capture.interval")
    assert interval["locked"] is True and interval["value"] == 5
    with pytest.raises(InvalidOptions) as e:
        store.save({"capture.interval": "30s"}, s["version"])
    assert e.value.errors == {
        "capture.interval": "Set by VEGAPUNK_CAPTURE_INTERVAL in the environment. Change it there."
    }
    # sending the value it already has is not a change
    store.save({"capture.interval": 5, "chat.max_steps": 9}, s["version"])
    assert 'interval = "1m"' in path.read_text()
    assert store.current().capture.interval == timedelta(seconds=5)


def test_without_the_environment_the_file_sets_capture_interval(path, clock):
    path.write_text('[capture]\ninterval = "1m"\n')
    store = make(path, clock, env={"VEGAPUNK_CAPTURE_INTERVAL": " "})
    assert store.current().capture.interval == timedelta(minutes=1)
    assert store.status()["locked"] == []


def test_an_environment_value_that_is_not_a_number_is_ignored(path, clock):
    store = make(path, clock, env={"VEGAPUNK_CAPTURE_INTERVAL": "soon"})
    assert store.current().capture.interval == timedelta(seconds=30)
    assert store.status()["locked"] == []
    assert store.status()["warnings"] == [
        "VEGAPUNK_CAPTURE_INTERVAL is ignored: it must be a whole number of seconds."
    ]


@pytest.mark.parametrize(("raw", "seconds", "bound"), [("7200", 3600, "3600"), ("0", 1, "1")])
def test_an_environment_value_out_of_bounds_is_clamped_and_still_locked(
    path, clock, raw, seconds, bound
):
    store = make(path, clock, env={"VEGAPUNK_CAPTURE_INTERVAL": raw})
    assert store.current().capture.interval == timedelta(seconds=seconds)
    s = store.status()
    assert s["locked"] == ["capture.interval"]
    assert s["warnings"] == [
        f"VEGAPUNK_CAPTURE_INTERVAL is {raw} seconds; {bound} is used, the nearest allowed value."
    ]
    with pytest.raises(InvalidOptions):
        store.save({"capture.interval": "30s"}, s["version"])


def test_the_write_is_atomic(path, clock, monkeypatch):
    store = make(path, clock)
    store.save({"chat.max_steps": 4}, store.status()["version"])
    before = path.read_text()

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        store.save({"chat.max_steps": 5}, store.status()["version"])
    assert path.read_text() == before
    assert sorted(p.name for p in path.parent.iterdir()) == ["vegapunk.toml"]
    assert store.current().chat.max_steps == 4


def test_a_deleted_file_is_written_again_with_the_defaults(path, clock):
    store = make(path, clock)
    store.save({"chat.max_steps": 4}, store.status()["version"])
    path.unlink()
    clock.now += 3
    assert store.current() == Options.defaults()
    assert path.exists()


def test_an_unreadable_file_keeps_the_last_good_values(path, clock, monkeypatch):
    store = make(path, clock)
    store.save({"chat.max_steps": 4}, store.status()["version"])
    from vegapunk.options import store as module

    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(module, "read", boom)
    hand_edit(path, "[chat]\nmax_steps = 5\n")
    clock.now += 3
    assert store.current().chat.max_steps == 4
    assert store.status()["error"] == "The settings file can't be read (PermissionError)."


def test_current_never_raises(path, clock, monkeypatch):
    store = make(path, clock)

    def boom(*a, **k):
        raise RuntimeError("anything")

    monkeypatch.setattr(os, "stat", boom)
    clock.now += 3
    assert store.current() == Options.defaults()
    assert store.status()["error"] == "The settings file can't be read (RuntimeError)."


def test_concurrent_saves_do_not_lose_updates(path, clock):
    store = make(path, clock)
    keys = ["chat.max_steps", "chat.max_lookups", "checks.max_steps", "checks.max_lookups"]
    errors = []

    def save(key):
        try:
            store.save({key: 2}, None)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=save, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    o = store.current()
    assert all(o[k] == 2 for k in keys)


def test_a_slow_save_does_not_block_readers(path, clock, monkeypatch):
    store = make(path, clock)
    from vegapunk.options import store as module

    real_write = module.write
    inside, release = threading.Event(), threading.Event()

    def slow_write(*a, **k):
        inside.set()
        assert release.wait(5)
        real_write(*a, **k)

    monkeypatch.setattr(module, "write", slow_write)
    saver = threading.Thread(target=store.save, args=({"chat.max_steps": 4}, None))
    saver.start()
    try:
        assert inside.wait(5)
        got = []
        clock.now += 3  # a check is due, but the save holds the lock
        reader = threading.Thread(target=lambda: got.append(store.current()))
        reader.start()
        reader.join(1)
        assert not reader.is_alive()
        assert got == [Options.defaults()]
        clock.now += 0.5  # not due: no lock wanted at all
        assert store.current() == Options.defaults()
    finally:
        release.set()
        saver.join(5)
    clock.now += 3
    assert store.current().chat.max_steps == 4


def test_a_read_error_clears_once_the_file_can_be_read(path, clock, monkeypatch):
    store = make(path, clock)
    from vegapunk.options import store as module

    real_read = module.read
    failing = [True]

    def flaky(*a, **k):
        if failing[0]:
            raise PermissionError("denied")
        return real_read(*a, **k)

    monkeypatch.setattr(module, "read", flaky)
    hand_edit(path, "[chat]\nmax_steps = 5\n")
    clock.now += 3
    assert store.current().chat.max_steps == 30
    assert store.status()["error"]
    failing[0] = False  # permissions fixed; the file itself did not change
    clock.now += 3
    assert store.current().chat.max_steps == 5
    assert store.status()["error"] is None


def test_overwrite_leaves_a_file_fixed_by_hand_alone(path, clock):
    store = make(path, clock)
    hand_edit(path, "[chat\n")
    clock.now += 3
    store.current()
    assert store.status()["error"]
    hand_edit(path, "[chat]\nmax_steps = 6\n")  # fixed within the 2 seconds
    o = store.overwrite()
    assert o.chat.max_steps == 6
    assert path.read_text() == "[chat]\nmax_steps = 6\n"


def test_an_edit_that_keeps_the_mtime_is_still_stale(path, clock):
    store = make(path, clock)
    opened = store.status()["version"]
    st = path.stat()
    path.write_text(path.read_text() + "\n# a note\n")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    with pytest.raises(StaleFile):
        store.save({"chat.max_steps": 4}, opened)


def test_compact_to_must_be_below_compact_at(path, clock):
    store = make(path, clock)
    with pytest.raises(InvalidOptions) as e:
        store.save({"context.compact_to": 0.9}, store.status()["version"])
    assert set(e.value.errors) == {"context.compact_at", "context.compact_to"}
    assert store.current() == Options.defaults()


def test_window_must_leave_room_for_max_tokens(path, clock):
    store = make(path, clock)
    with pytest.raises(InvalidOptions) as e:
        store.save({"context.window": 16384}, store.status()["version"])
    assert set(e.value.errors) == {
        "context.window",
        "chat.max_tokens",
        "checks.max_tokens",
        "fixes.max_tokens",
    }
    # Lowering max_tokens in the same save makes room.
    store.save(
        {
            "context.window": 16384,
            "chat.max_tokens": 4096,
            "checks.max_tokens": 4096,
            "fixes.max_tokens": 4096,
        },
        store.status()["version"],
    )
    assert store.current().context.window == 16384


def test_a_file_breaking_the_context_rule_keeps_the_last_good_values(path, clock):
    store = make(path, clock)
    store.current()
    hand_edit(path, "[context]\ncompact_at = 0.5\ncompact_to = 0.6\n")
    clock.now += 3
    assert store.current() == Options.defaults()
    error = store.status()["error"]
    assert "Line 3: context.compact_to" in error and "compact_to must be below compact_at." in error


def test_a_max_tokens_that_leaves_no_room_in_the_window_is_named_too(path, clock):
    store = make(path, clock)
    store.save({"context.window": 20000}, store.status()["version"])
    with pytest.raises(InvalidOptions) as e:
        store.save({"chat.max_tokens": 30000}, store.status()["version"])
    assert set(e.value.errors) == {"context.window", "chat.max_tokens"}
    assert e.value.errors["chat.max_tokens"] == (
        "Must be at least 2048 tokens below the context window (20000)."
    )
