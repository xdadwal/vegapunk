from datetime import UTC, datetime, timedelta

from vegapunk.capture.ingest import ingest
from vegapunk.capture.records import ContainerList, ContainerObservation
from vegapunk.options import Options
from vegapunk.timefmt import z
from vegapunk.watch.findings import record_investigation
from vegapunk.watch.rules import RULE_TITLES, Signal, active_oom_keys, evaluate, rule_title

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
T = int(NOW.timestamp())
MIB = 1024 * 1024


def container(
    conn,
    cid="c1",
    name="web",
    state="running",
    restarts=0,
    removed=False,
    oom=0,
    marker=None,
    code=None,
    health=None,
    seen="2025-12-31T12:00:00Z",
):
    conn.execute(
        "INSERT INTO containers (id, name, image, state, health, restart_count, first_seen_at, "
        "last_seen_at, removed_at, oom_killed, exit_marker, exit_code) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            cid,
            name,
            "img",
            state,
            health,
            restarts,
            seen,
            "x",
            "x" if removed else None,
            oom,
            marker,
            code,
        ),
    )
    conn.commit()


def host_rows(conn, values, *, start=600, step=15, res=0, field="cpu_pct"):
    """values: one per sample, oldest first, ending at now (or `start` seconds before)."""
    ts = T - start
    for v in values:
        conn.execute(f"INSERT INTO host_metrics (res, ts, {field}) VALUES (?,?,?)", (res, ts, v))
        ts += step
    conn.commit()


def full(value, n=41):
    return [value] * n


def mem_rows(conn, pcts, start=600, step=15):
    ts = T - start
    for p in pcts:
        used = None if p is None else int(p * 10)
        conn.execute(
            "INSERT INTO host_metrics (res, ts, mem_used, mem_total) VALUES (0,?,?,1000)",
            (ts, used),
        )
        ts += step
    conn.commit()


def cont_rows(conn, cid, pcts, limit=512 * MIB, start=600, step=15, cpu=None):
    ts = T - start
    for p in pcts:
        used = None if p is None else int(limit * p / 100) if limit else 100
        conn.execute(
            "INSERT INTO container_metrics (container_id, res, ts, cpu_pct, mem_used, mem_limit) "
            "VALUES (?,0,?,?,?,?)",
            (cid, ts, cpu, used, limit),
        )
        ts += step
    conn.commit()


def disk_row(conn, ts, used, total=100, res=0):
    conn.execute(
        "INSERT INTO host_metrics (res, ts, disk_used, disk_total) VALUES (?,?,?,?)",
        (res, ts, used, total),
    )


def keys(conn, **kw):
    return {s.key for s in evaluate(conn, NOW, **kw)}


# restart loop (fixtures go through the real ingest)
# Three restarts in 15 minutes: wider than the default (2 in 5 minutes), for the older cases.
WIDE = Options.defaults().replace(
    {"rules.restarts": 3, "rules.restart_window": timedelta(minutes=15)}
)


def test_two_restarts_in_five_minutes_fire_by_default(conn):
    for ago, count in [(6, 0), (4, 1), (1, 2)]:
        see(conn, ago, count)
    (s,) = evaluate(conn, NOW)
    assert s == Signal("restart_loop:web", "restart_loop", "web", "Restarted 2 times in 4 min.")


def see(conn, ago_min, count, cid="c1", name="web", state="running"):
    at = NOW - timedelta(minutes=ago_min)
    ingest(
        conn, at, [ContainerList((ContainerObservation(cid, name, "img", state, None, count, at),))]
    )


def test_three_single_restarts_in_the_window_fire(conn):
    for ago, count in [(14, 0), (11, 1), (7, 2), (3, 3)]:
        see(conn, ago, count)
    (s,) = evaluate(conn, NOW, options=WIDE)
    assert s == Signal("restart_loop:web", "restart_loop", "web", "Restarted 3 times in 11 min.")


def test_two_restarts_do_nothing(conn):
    for ago, count in [(14, 0), (8, 1), (3, 2)]:
        see(conn, ago, count)
    assert keys(conn) == set()


def test_one_cycle_jumping_zero_to_three_fires(conn):
    see(conn, 10, 0)
    see(conn, 5, 3)
    assert keys(conn) == {"restart_loop:web"}


def test_restarts_spread_over_forty_minutes_do_not_fire(conn):
    for ago, count in [(41, 0), (40, 1), (25, 2), (10, 3)]:
        see(conn, ago, count)
    assert keys(conn) == set()


def test_a_count_going_down_contributes_nothing(conn):
    see(conn, 12, 10)
    see(conn, 8, 2)  # recreated with a lower count
    see(conn, 4, 4)  # +2
    assert keys(conn, options=WIDE) == set()
    see(conn, 2, 5)  # +1 makes three
    assert keys(conn, options=WIDE) == {"restart_loop:web"}


def test_removed_container_restart_loop_is_ignored(conn):
    see(conn, 10, 0)
    see(conn, 5, 3)
    ingest(conn, NOW - timedelta(minutes=1), [ContainerList(())])
    assert keys(conn) == set()


def two_with_one_name(conn):
    """An old container and its replacement, both in one listing (as Docker can report)."""
    at = NOW - timedelta(minutes=10)
    old = ContainerObservation("old", "web", "img", "running", None, 0, at)
    ingest(conn, at, [ContainerList((old,))])
    at = NOW - timedelta(minutes=2)
    new = ContainerObservation("new", "web", "img", "running", None, 0, at)
    ingest(conn, at, [ContainerList((old, new))])
    # the newer row has the later last_seen_at only if seen later; make old older explicitly
    conn.execute("UPDATE containers SET last_seen_at = '2026-01-01T11:00:00Z' WHERE id = 'old'")
    conn.commit()


def test_only_the_newest_row_for_a_name_is_used(conn):
    two_with_one_name(conn)
    conn.execute("UPDATE containers SET oom_killed = 1, exit_marker = 'm' WHERE id = 'old'")
    conn.commit()
    assert keys(conn) == set()
    conn.execute("UPDATE containers SET oom_killed = 1, exit_marker = 'm' WHERE id = 'new'")
    conn.commit()
    assert [s.key for s in evaluate(conn, NOW)] == ["oom_kill:web"]


def test_duplicate_names_give_unique_keys_for_memory(conn):
    two_with_one_name(conn)
    cont_rows(conn, "old", full(95))
    cont_rows(conn, "new", full(95))
    assert [s.key for s in evaluate(conn, NOW)] == ["high_memory:web"]


# out of memory


def test_oom_fires_once_per_marker(conn):
    container(conn, state="exited", oom=1, marker="m1")
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule, s.marker) == ("oom_kill:web", "oom_kill", "m1")
    assert s.summary == "Killed for running out of memory."
    record_investigation(conn, "oom_kill:web", "watch", NOW, "finding", marker="m1")
    assert keys(conn) == set()
    conn.execute("UPDATE containers SET exit_marker = 'm2'")
    conn.commit()
    assert keys(conn) == {"oom_kill:web"}


def test_oom_needs_marker_and_flag_and_not_removed(conn):
    container(conn, "a", "a", oom=1, marker=None)
    container(conn, "b", "b", oom=0, marker="m")
    container(conn, "c", "c", oom=1, marker="m", removed=True)
    assert keys(conn) == set()


def test_active_oom_keys_hold_while_the_newest_row_is_oom_killed(conn):
    container(conn, "a", "a", state="exited", oom=1, marker="m1")
    container(conn, "b", "b", oom=0, marker="m")
    container(conn, "c", "c", oom=1, marker="m", removed=True)
    record_investigation(conn, "oom_kill:a", "watch", NOW, "finding", marker="m1")
    assert evaluate(conn, NOW) == []  # the marker is used: no new signal ...
    assert active_oom_keys(conn) == {"oom_kill:a"}  # ... but the kill still holds
    conn.execute("UPDATE containers SET oom_killed = 0 WHERE id = 'a'")
    conn.commit()
    assert active_oom_keys(conn) == set()


# sustained host cpu


def test_host_cpu_at_90_for_ten_minutes_fires(conn):
    host_rows(conn, full(90))
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule, s.summary) == ("high_cpu:host", "high_cpu", "CPU at 90% for 10 min.")


def test_host_cpu_one_low_sample_does_not_fire(conn):
    host_rows(conn, [90] * 20 + [89.9] + [90] * 20)
    assert keys(conn) == set()


def test_host_cpu_under_ten_minutes_does_not_fire(conn):
    host_rows(conn, full(95, 21), start=300)
    assert keys(conn) == set()


def test_host_cpu_coverage_boundary(conn):
    # 32 of 40 expected samples is exactly 80%: spaced to keep gaps within 2x the interval
    host_rows(conn, full(95, 33), start=600, step=19)  # ends at T+26; keep inside window
    conn.execute("DELETE FROM host_metrics WHERE ts > ?", (T,))
    conn.commit()
    # 32 samples remain in the window with gaps of 19 s
    assert keys(conn) == {"high_cpu:host"}


def test_host_cpu_under_coverage_does_not_fire(conn):
    host_rows(conn, full(95, 31), start=600, step=19)
    conn.execute("DELETE FROM host_metrics WHERE ts > ?", (T,))
    conn.commit()
    # 31 samples is under 80% (and the tail is short)
    assert keys(conn) == set()


def test_host_cpu_gap_over_twice_interval_does_not_fire(conn):
    host_rows(conn, full(95, 21), start=600)  # up to T-300
    host_rows(conn, full(95, 21), start=300 - 31)  # restart after a 46 s gap
    assert keys(conn) == set()


def test_host_cpu_gap_of_exactly_twice_interval_fires(conn):
    host_rows(conn, full(95, 21), start=600)  # up to T-300
    host_rows(conn, full(95, 20), start=300 - 15)  # next at T-285+... see below
    # first batch ends T-300, second starts T-285: gap 15. Remove one to make a 30 s gap.
    conn.execute("DELETE FROM host_metrics WHERE ts = ?", (T - 285,))
    conn.commit()
    assert keys(conn) == {"high_cpu:host"}


def test_host_cpu_null_sample_breaks_run(conn):
    host_rows(conn, [95] * 20 + [None] + [95] * 20)
    assert keys(conn) == set()


def test_host_cpu_stale_samples_do_not_fire(conn):
    host_rows(conn, full(95), start=1200)
    assert keys(conn) == set()


# memory


def test_host_memory_fires(conn):
    mem_rows(conn, full(94))
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule, s.summary) == (
        "high_memory:host",
        "high_memory",
        "Memory at 94% for 10 min.",
    )


def test_host_memory_below_does_not_fire(conn):
    mem_rows(conn, full(89))
    assert keys(conn) == set()


def test_container_memory_against_its_own_limit(conn):
    container(conn)
    cont_rows(conn, "c1", full(94))
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule, s.subject) == ("high_memory:web", "high_memory", "web")
    assert s.summary == "Memory at 94% of its 512 MiB limit for 10 min."


def test_container_memory_below_90_does_not_fire(conn):
    container(conn)
    cont_rows(conn, "c1", [94] * 20 + [89] + [94] * 20)
    assert keys(conn) == set()


def test_container_without_limit_never_fires(conn):
    container(conn)
    cont_rows(conn, "c1", full(99), limit=None)
    assert keys(conn) == set()
    conn.execute("UPDATE container_metrics SET mem_limit = 0")
    conn.commit()
    assert keys(conn) == set()


def test_container_cpu_never_fires(conn):
    container(conn)
    cont_rows(conn, "c1", full(10), cpu=99.0)
    assert keys(conn) == set()


def test_stopped_or_removed_container_memory_ignored(conn):
    container(conn, "a", "a", state="exited")
    container(conn, "b", "b", removed=True)
    cont_rows(conn, "a", full(99))
    cont_rows(conn, "b", full(99))
    assert keys(conn) == set()


def test_interval_scales_the_expected_samples(conn):
    host_rows(conn, [95] * 11, start=600, step=60)  # 11 samples a minute apart
    assert keys(conn) == set()  # gap 60 > 2 x 15
    assert keys(conn, interval=60) == {"high_cpu:host"}


# disk


def test_disk_at_91_percent_fires(conn):
    disk_row(conn, T - 15, 91)
    conn.commit()
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule, s.summary) == (
        "disk_filling:host",
        "disk_filling",
        "Storage at 91% used.",
    )


def test_disk_at_89_percent_does_not_fire(conn):
    disk_row(conn, T - 15, 89)
    conn.commit()
    assert keys(conn) == set()


def trend(conn, start_pct, per_hour, hours=6.0, noise=None):
    n = int(hours * 12)
    for i in range(n + 1):
        ts = T - int(hours * 3600) + i * 300
        pct = start_pct + per_hour * (ts - (T - hours * 3600)) / 3600
        if noise:
            pct += noise[i % len(noise)]
        disk_row(conn, ts, pct, res=300)
    conn.commit()


def clear(conn):
    conn.execute("DELETE FROM host_metrics")
    conn.commit()


def test_a_rising_disk_below_the_threshold_raises_nothing(conn):
    # 50% to 80% over 6 h, a steady 5 points an hour: storage warns only at its threshold.
    trend(conn, 50.0, 5.0)
    assert keys(conn) == set()


# a filesystem of the host that is nearly full
def fs_pct(conn, ts, **mounts):
    for mount, value in mounts.items():
        conn.execute(
            "INSERT INTO host_series (metric, instance, res, ts, value) VALUES ('fs_pct',?,0,?,?)",
            ("/" + mount.replace("_", "/"), ts, value),
        )
    conn.commit()


def test_a_nearly_full_filesystem_fires_for_the_host(conn):
    fs_pct(conn, T, mnt_tank=95.4, srv=20.0)
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.subject) == ("disk_filling:host", "host")
    assert s.summary == "Filesystem /mnt/tank at 95% used."


def test_several_full_filesystems_are_one_signal_naming_the_fullest(conn):
    fs_pct(conn, T - 15, mnt_tank=95.0, srv=99.0, boot=90.0, home=89.9)
    (s,) = evaluate(conn, NOW)
    assert s.summary == "Filesystem /srv at 99% used. 2 more are at 90% or more."
    fs_pct(conn, T, mnt_tank=95.0, srv=99.0)
    assert (
        evaluate(conn, NOW)[0].summary == "Filesystem /srv at 99% used. 1 more is at 90% or more."
    )


def test_filesystems_below_the_line_or_only_in_old_readings_do_not_fire(conn):
    fs_pct(conn, T, mnt_tank=89.9)
    assert keys(conn) == set()
    fs_pct(conn, T - 600, srv=99.0)  # long ago, and not in the newest reading
    assert keys(conn) == set()
    conn.execute("DELETE FROM host_series WHERE ts = ?", (T,))
    conn.commit()
    assert keys(conn) == set()  # only the stale reading is left


def test_only_the_newest_reading_counts(conn):
    fs_pct(conn, T - 15, srv=99.0)
    fs_pct(conn, T, srv=50.0)
    assert keys(conn) == set()


def test_the_measured_disk_comes_first_and_there_is_still_one_storage_signal(conn):
    disk_row(conn, T, 95)
    conn.commit()
    fs_pct(conn, T, srv=99.0)
    (s,) = evaluate(conn, NOW)
    assert s.summary == "Storage at 95% used."


def test_only_a_recent_disk_reading_fires(conn):
    disk_row(conn, T - 600, 95)  # long ago: the disk is no longer measured
    conn.commit()
    assert keys(conn) == set()
    fs_pct(conn, T, srv=99.0)  # so the filesystems decide
    (s,) = evaluate(conn, NOW)
    assert s.summary == "Filesystem /srv at 99% used."
    disk_row(conn, T - 15, 95)  # within the gap a capture may leave
    conn.commit()
    assert evaluate(conn, NOW)[0].summary == "Storage at 95% used."


def test_a_rolled_up_or_other_hosts_filesystem_reading_is_ignored(conn):
    conn.execute("INSERT INTO hosts (id, key) VALUES (2, 'other')")
    conn.execute(
        "INSERT INTO host_series (host_id, metric, instance, res, ts, value) "
        "VALUES (2, 'fs_pct', '/srv', 0, ?, 99), (1, 'fs_pct', '/srv', 300, ?, 99)",
        (T, T),
    )
    conn.commit()
    assert keys(conn) == set()


# container_down and container_unhealthy


def finished(seconds_ago):
    return (NOW - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")


def test_down_fires_after_two_intervals_with_its_summary(conn):
    container(conn, state="exited", code=1, marker=finished(31))
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule) == ("container_down:web", "container_down")
    assert s.summary == "Stopped with exit code 1 at 11:59 AM UTC."


def test_down_waits_for_two_intervals(conn):
    container(conn, state="exited", code=1, marker=finished(29))
    assert keys(conn) == set()
    assert keys(conn, interval=10) == {"container_down:web"}


def test_down_summary_uses_twelve_hour_clock(conn):
    marker = (NOW - timedelta(hours=11, minutes=55)).strftime("%Y-%m-%dT%H:%M:%SZ")
    container(conn, state="dead", code=2, marker=marker)
    (s,) = evaluate(conn, NOW)
    assert s.summary == "Stopped with exit code 2 at 12:05 AM UTC."


def test_down_ignores_clean_interrupted_killed_and_stopped_exits(conn):
    for i, code in enumerate([0, 130, 137, 143]):
        container(conn, f"c{i}", f"n{i}", state="exited", code=code, marker=finished(600))
    assert keys(conn) == set()


def test_down_needs_an_exited_state_a_code_and_a_marker(conn):
    container(conn, "a", "a", state="running", code=1, marker=finished(600))
    container(conn, "b", "b", state="exited", code=None, marker=finished(600))
    container(conn, "c", "c", state="exited", code=1, marker=None)
    container(conn, "d", "d", state="exited", code=1, marker="garbage")
    container(conn, "e", "e", state="exited", code=1, marker=finished(600), removed=True)
    assert keys(conn) == set()


def test_down_ignores_an_exit_from_before_vegapunk_first_saw_the_container(conn):
    container(
        conn, state="exited", code=1, marker=finished(3600), seen=z(NOW - timedelta(minutes=30))
    )
    assert keys(conn) == set()


def test_down_fires_for_an_exit_after_vegapunk_first_saw_the_container(conn):
    container(
        conn, state="exited", code=1, marker=finished(600), seen=z(NOW - timedelta(minutes=30))
    )
    assert keys(conn) == {"container_down:web"}


def test_down_needs_a_readable_first_seen_time(conn):
    container(conn, state="exited", code=1, marker=finished(600), seen="x")
    assert keys(conn) == set()


def test_down_fires_for_a_container_that_crashed_before_its_first_capture(conn):
    # Created and crashed after this process started, between two captures.
    started = NOW - timedelta(hours=1)
    container(
        conn, state="exited", code=1, marker=finished(600), seen=z(NOW - timedelta(minutes=5))
    )
    assert keys(conn) == set()  # no process-start allowance without started_at
    assert keys(conn, started_at=started) == {"container_down:web"}


def test_down_ignores_an_exit_from_before_both_first_seen_and_process_start(conn):
    container(
        conn, state="exited", code=1, marker=finished(7200), seen=z(NOW - timedelta(minutes=5))
    )
    assert keys(conn, started_at=NOW - timedelta(hours=1)) == set()


def test_down_summary_names_the_date_when_the_exit_was_not_today(conn):
    marker = (NOW - timedelta(hours=13)).strftime("%Y-%m-%dT%H:%M:%SZ")
    container(conn, state="exited", code=3, marker=marker, seen=z(NOW - timedelta(days=2)))
    (s,) = evaluate(conn, NOW)
    assert s.summary == "Stopped with exit code 3 at 11:00 PM UTC on Dec 31."


def test_unhealthy_fires_only_for_running_and_unhealthy(conn):
    container(conn, "a", "a", state="running", health="unhealthy")
    container(conn, "b", "b", state="running", health="healthy")
    container(conn, "c", "c", state="running", health=None)
    container(conn, "d", "d", state="exited", health="unhealthy")
    container(conn, "e", "e", state="running", health="unhealthy", removed=True)
    (s,) = evaluate(conn, NOW)
    assert (s.key, s.rule) == ("container_unhealthy:a", "container_unhealthy")
    assert s.summary == "Its health check reports unhealthy."


def test_every_rule_has_a_title_naming_its_subject():
    def title(rule, subject):
        return rule_title(Signal(f"{rule}:{subject}", rule, subject, "s"))

    assert title("restart_loop", "web") == "web keeps restarting"
    assert title("oom_kill", "web") == "web ran out of memory"
    assert title("high_cpu", "host") == "Host CPU has been high"
    assert title("high_memory", "db") == "db memory has been high"
    assert title("high_memory", "host") == "Host memory has been high"
    assert title("disk_filling", "host") == "Storage is filling up"
    assert title("container_down", "web") == "web stopped with an error"
    assert title("container_unhealthy", "web") == "web is unhealthy"
    assert set(RULE_TITLES) == {
        "restart_loop",
        "oom_kill",
        "high_cpu",
        "high_memory",
        "disk_filling",
        "container_down",
        "container_unhealthy",
        "running_hot",
    }


def test_a_rollback_copy_raises_no_signal(conn):
    # a stopped copy kept by an update: it exited, and was kept on purpose
    container(
        conn,
        cid="c2",
        name="web.vegapunk-rollback-a1b2",
        state="exited",
        code=1,
        marker=finished(300),
    )
    container(
        conn, cid="c3", name="db.vegapunk-rollback-x9", state="exited", oom=1, marker=finished(300)
    )
    assert keys(conn) == set()
    container(conn, cid="c1", name="web", state="exited", code=1, marker=finished(300))
    assert keys(conn) == {"container_down:web"}


def test_helpers_raise_no_signal(conn):
    container(
        conn,
        cid="h1",
        name="vegapunk-host-command-abc123def456",
        state="exited",
        code=1,
        marker=finished(300),
    )
    assert keys(conn) == set()


def test_helpers_raise_no_signal_from_any_rule(conn):
    # A helper that would trip every container rule if it had a normal name.
    helper = "vegapunk-host-command-abc123def456"
    for ago, count in [(6, 0), (4, 1), (1, 2)]:
        see(conn, ago, count, cid="h1", name=helper)
    conn.execute(
        "UPDATE containers SET state = 'exited', exit_code = 1, exit_marker = ?, oom_killed = 1, "
        "health = 'unhealthy' WHERE id = 'h1'",
        (finished(300),),
    )
    cont_rows(conn, "h1", full(94))
    conn.commit()
    assert keys(conn) == set()
    # Running and unhealthy, with high memory: still nothing.
    conn.execute("UPDATE containers SET state = 'running' WHERE id = 'h1'")
    conn.commit()
    assert keys(conn) == set()
    # The control: the same container under a normal name fires the container rules.
    conn.execute("UPDATE containers SET name = 'web' WHERE id = 'h1'")
    conn.commit()
    assert {k.split(":")[0] for k in keys(conn)} >= {
        "restart_loop",
        "oom_kill",
        "high_memory",
        "container_unhealthy",
    }


# running hot: a sensor at or above its own limit for `rules.sustain`


def sensor_rows(conn, name, temps, *, high=None, crit=None, start=600, step=15, host_id=1):
    ts = T - start
    for t in temps:
        rows = [("temp", t)] + [(m, v) for m, v in (("temp_high", high), ("temp_crit", crit)) if v]
        for metric, value in rows:
            conn.execute(
                "INSERT INTO host_series (host_id, metric, instance, res, ts, value) "
                "VALUES (?,?,?,0,?,?)",
                (host_id, metric, name, ts, value),
            )
        ts += step
    conn.commit()


def test_a_sensor_at_its_high_limit_for_the_whole_window_runs_hot(conn):
    sensor_rows(conn, "coretemp Package id 0", full(92.0), high=85.0, crit=100.0)
    signals = [s for s in evaluate(conn, NOW) if s.rule == "running_hot"]
    assert [(s.key, s.subject) for s in signals] == [("running_hot:host", "host")]
    assert signals[0].summary == (
        "Sensor coretemp Package id 0 at 92.0 °C, at or above its high limit of 85.0 °C for 10 min."
    )
    assert rule_title(signals[0]) == "Host is running hot"


def test_without_a_high_limit_the_critical_one_counts(conn):
    sensor_rows(conn, "cpu-thermal", full(91.0), crit=90.0)
    [signal] = [s for s in evaluate(conn, NOW) if s.rule == "running_hot"]
    assert "its critical limit of 90.0 °C" in signal.summary


def test_a_sensor_without_limits_never_runs_hot(conn):
    sensor_rows(conn, "nvme Composite", full(120.0))
    assert "running_hot:host" not in keys(conn)


def test_one_dip_below_the_limit_or_too_short_a_spell_does_not_fire(conn):
    sensor_rows(conn, "a", full(92.0)[:-5] + [84.0] + full(92.0, 4), high=85.0)
    sensor_rows(conn, "b", full(92.0, 10), high=85.0, start=135)
    assert "running_hot:host" not in keys(conn)


def test_several_hot_sensors_are_one_signal_naming_the_furthest_over(conn):
    sensor_rows(conn, "a", full(87.0), high=85.0)
    sensor_rows(conn, "b", full(99.0), high=90.0)
    sensor_rows(conn, "c", full(70.0), high=85.0)
    [signal] = [s for s in evaluate(conn, NOW) if s.rule == "running_hot"]
    assert signal.summary.startswith("Sensor b at 99.0 °C")
    assert signal.summary.endswith(" 1 more is at or above its limit.")


def test_another_hosts_sensor_is_ignored(conn):
    conn.execute("INSERT INTO hosts (id, key) VALUES (2, 'other')")
    sensor_rows(conn, "a", full(99.0), high=85.0, host_id=2)
    assert "running_hot:host" not in keys(conn)
