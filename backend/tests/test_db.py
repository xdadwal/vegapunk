import sqlite3

import pytest

from vegapunk.config import Settings
from vegapunk.db import (
    DataDirError,
    SchemaTooNew,
    _migration_files,
    connect,
    migrate,
    prepare_data_dir,
)

LATEST = 38


def test_migrate_creates_tables_and_is_repeatable(tmp_path):
    conn = connect(tmp_path / "v.db")
    assert migrate(conn) == LATEST
    assert migrate(conn) == LATEST
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "admin",
        "sessions",
        "sign_in_failures",
        "host_metrics",
        "containers",
        "ai_settings",
        "conversations",
        "ai_models",
        "ai_capabilities",
    } <= names


def test_no_time_zone_is_kept(tmp_path):
    conn = connect(tmp_path / "v.db")
    migrate(conn)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "display_settings" not in tables
    assert "timezone" not in {r["name"] for r in conn.execute("PRAGMA table_info(hosts)")}


def test_refuses_database_from_newer_version(tmp_path):
    conn = connect(tmp_path / "v.db")
    conn.execute("PRAGMA user_version = 999")
    with pytest.raises(SchemaTooNew):
        migrate(conn)


def test_unwritable_data_dir_names_the_path(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(DataDirError, match=str(blocker)):
        prepare_data_dir(Settings(data_dir=blocker / "sub", static_dir=None, secure_cookies=False))


def test_foreign_keys_are_on(tmp_path):
    assert connect(tmp_path / "v.db").execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_startup_fails_on_newer_schema(settings):
    from fastapi.testclient import TestClient

    from vegapunk.app import create_app

    settings.data_dir.mkdir(parents=True)
    conn = connect(settings.db_path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(SchemaTooNew), TestClient(create_app(settings)):
        pass


def test_0005_adds_the_watch_switch_on_to_a_database_at_0004(tmp_path):
    conn = connect(tmp_path / "v.db")
    for number, sql in _migration_files():
        if number <= 4:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    conn.execute("UPDATE check_settings SET enabled = 0, hour = 7, last_error = 'x' WHERE id = 1")
    conn.execute(
        "INSERT INTO findings (key, subject, title, diagnosis, suggested_fix, status, trigger, "
        "first_seen_at, last_seen_at) VALUES ('k', 'web', 't', 'd', 'f', 'open', 'watch', "
        "'2026-11-27T00:00:00Z', '2026-11-27T00:00:00Z')"
    )
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT * FROM check_settings WHERE id = 1").fetchone()
    assert (row["enabled"], row["hour"], row["last_error"], row["watch_enabled"]) == (0, 7, "x", 1)
    assert [r["key"] for r in conn.execute("SELECT key FROM findings")] == ["k"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE check_settings SET watch_enabled = 2 WHERE id = 1")


def _at(conn, version):
    for number, sql in _migration_files():
        if number <= version:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")


def _only(conn, version):
    sql = dict(_migration_files())[version]
    conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")


def _finding(conn, key="k"):
    return conn.execute(
        "INSERT INTO findings (key, subject, title, diagnosis, suggested_fix, status, trigger, "
        "first_seen_at, last_seen_at) VALUES (?, 'web', 't', 'd', 'f', 'open', 'watch', "
        "'2026-11-27T00:00:00Z', '2026-11-27T00:00:00Z')",
        (key,),
    ).lastrowid


def test_0006_links_conversations_to_findings_on_a_database_at_0005(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 5)
    conn.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) "
        "VALUES ('c1', 'Old one', '2026-11-01T00:00:00Z', '2026-11-02T00:00:00Z')"
    )
    fid = _finding(conn)
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT * FROM conversations WHERE id = 'c1'").fetchone()
    assert (row["title"], row["updated_at"], row["finding_id"]) == (
        "Old one",
        "2026-11-02T00:00:00Z",
        None,
    )

    conn.execute("UPDATE conversations SET finding_id = ? WHERE id = 'c1'", (fid,))
    with pytest.raises(sqlite3.IntegrityError):  # at most one conversation per finding
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, finding_id) "
            "VALUES ('c2', 'x', 'a', 'a', ?)",
            (fid,),
        )
    # many conversations may have no finding
    for cid in ("c3", "c4"):
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) "
            "VALUES (?, 'x', 'a', 'a')",
            (cid,),
        )
    with pytest.raises(sqlite3.IntegrityError):  # the finding must exist
        conn.execute("UPDATE conversations SET finding_id = 999 WHERE id = 'c3'")

    conn.execute("DELETE FROM findings WHERE id = ?", (fid,))
    row = conn.execute("SELECT * FROM conversations WHERE id = 'c1'").fetchone()
    assert row is not None and row["finding_id"] is None


def test_migration_18_keeps_existing_findings_done(tmp_path):
    conn = connect(tmp_path / "v.db")
    for number, sql in _migration_files():
        if number <= 17:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
    conn.execute(
        "INSERT INTO findings (key, subject, title, diagnosis, suggested_fix, status, trigger, "
        "first_seen_at, last_seen_at) VALUES ('k','s','t','d','f','open','watch','a','b')"
    )
    conn.commit()
    assert migrate(conn) == LATEST
    assert conn.execute("SELECT agent_state FROM findings").fetchone()[0] == "done"
    assert conn.execute("SELECT exit_code FROM containers LIMIT 1").fetchone() is None


def _ai_settings(conn, instructions):
    conn.execute(
        "INSERT INTO ai_settings (id, base_url, model, instructions, updated_at) "
        "VALUES (1, 'https://x.example/v1', 'm', ?, '2026-11-30T10:00:00+00:00')",
        (instructions,),
    )
    conn.commit()


def test_migration_19_makes_the_host_instructions_the_about_host_prompt(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 18)
    text = '  Media lives on `tank`.\n"Quotes", \\backslash, {braces}, caf\u00e9 \U0001f600\n'
    _ai_settings(conn, text)
    assert migrate(conn) == LATEST
    rows = [dict(r) for r in conn.execute("SELECT * FROM agent_prompts")]
    assert rows == [{"key": "about_host", "text": text, "updated_at": "2026-11-30T10:00:00+00:00"}]
    assert conn.execute("SELECT instructions FROM ai_settings").fetchone()[0] == text
    assert migrate(conn) == LATEST  # once: a second run copies nothing again
    assert conn.execute("SELECT count(*) FROM agent_prompts").fetchone()[0] == 1


@pytest.mark.parametrize("instructions", ["", "   \n\t "])
def test_migration_19_copies_no_empty_instructions(tmp_path, instructions):
    conn = connect(tmp_path / "v.db")
    _at(conn, 18)
    _ai_settings(conn, instructions)
    assert migrate(conn) == LATEST
    assert conn.execute("SELECT count(*) FROM agent_prompts").fetchone()[0] == 0


def test_migration_19_without_ai_settings(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 18)
    assert migrate(conn) == LATEST
    assert conn.execute("SELECT count(*) FROM agent_prompts").fetchone()[0] == 0


def test_migration_20_adds_agent_runs_and_prices_to_an_old_database(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 19)
    _ai_settings(conn, "")
    assert migrate(conn) == LATEST
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"agent_runs", "agent_run_events"} <= names
    row = conn.execute("SELECT model, price_in, price_out FROM ai_settings").fetchone()
    assert (row["model"], row["price_in"], row["price_out"]) == ("m", None, None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO agent_runs (kind, model, started_at) VALUES ('other', 'm', 'x')")
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "agent_runs_finding",
        "agent_runs_kind",
        "agent_runs_fix",
        "agent_runs_conversation",
    } <= indexes


def _fix(conn, finding_id, status, decided_at=None):
    return conn.execute(
        "INSERT INTO fixes (finding_id, finding_title, kind, target_id, target_name, summary, "
        "prompt, prompt_edited, status, report, created_at, decided_at) "
        "VALUES (?, 't', 'container', 'cid', 'web', 's', 'p', 1, ?, 'r', 'c', ?)",
        (finding_id, status, decided_at),
    ).lastrowid


def test_migration_21_rebuilds_fixes_keeping_fixes_steps_and_run_links(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 20)
    finding = _finding(conn)
    done = _fix(conn, finding, "done", "d")
    rejected = _fix(conn, finding, "rejected", "d")
    second = _finding(conn, "k2")
    proposed = _fix(conn, second, "proposed")
    for position in (1, 2):
        conn.execute(
            "INSERT INTO fix_steps (fix_id, position, at, tool, input, output, ok) "
            "VALUES (?, ?, 'a', 'container_action', 'restart', 'Restarted.', 1)",
            (done, position),
        )
    run = conn.execute(
        "INSERT INTO agent_runs (kind, fix_id, model, started_at) VALUES ('fix', ?, 'm', 's')",
        (done,),
    ).lastrowid
    conn.commit()
    before = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]

    assert migrate(conn) == LATEST

    after = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]
    assert [{k: r[k] for k in before[0]} for r in after] == before
    assert {r["id"]: r["approved_by"] for r in after} == {
        done: "you",
        rejected: None,
        proposed: None,
    }
    assert {r["verification"] for r in after} == {"not_applicable"}
    assert {(r["verified_at"], r["rollback_container"], r["new_container_id"]) for r in after} == {
        (None, None, None)
    }
    steps = conn.execute("SELECT fix_id, position FROM fix_steps ORDER BY position").fetchall()
    assert [tuple(s) for s in steps] == [(done, 1), (done, 2)]
    assert conn.execute("SELECT fix_id FROM agent_runs WHERE id = ?", (run,)).fetchone()[0] == done
    temp = conn.execute("SELECT name FROM sqlite_temp_master WHERE type='table'").fetchall()
    assert temp == []
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    # The rebuilt table keeps its rules: one live fix per finding, the steps cascade.
    with pytest.raises(sqlite3.IntegrityError):
        _fix(conn, second, "approved")
    conn.execute("UPDATE fixes SET kind = 'docker' WHERE id = ?", (rejected,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET kind = 'other' WHERE id = ?", (rejected,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET verification = 'maybe' WHERE id = ?", (rejected,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET approved_by = 'someone' WHERE id = ?", (rejected,))
    conn.execute("DELETE FROM fixes WHERE id = ?", (done,))
    assert conn.execute("SELECT count(*) FROM fix_steps").fetchone()[0] == 0
    assert conn.execute("SELECT fix_id FROM agent_runs").fetchone()[0] is None


def test_migration_21_adds_the_permission_level(tmp_path):
    conn = connect(tmp_path / "v.db")
    assert migrate(conn) == LATEST
    rows = [dict(r) for r in conn.execute("SELECT * FROM agent_settings")]
    assert rows == [{"id": 1, "permission_level": "ask_first"}]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE agent_settings SET permission_level = 'anything'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO agent_settings (id) VALUES (2)")


def test_migration_24_rejects_host_fixes_proposed_before_they_could_run(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 23)
    finding = _finding(conn)
    host = _fix(conn, finding, "proposed")
    container = _fix(conn, _finding(conn, "k2"), "proposed")
    old = _fix(conn, _finding(conn, "k3"), "rejected", "d")
    conn.execute("UPDATE fixes SET kind = 'host' WHERE id IN (?, ?)", (host, old))
    conn.commit()
    assert migrate(conn) == LATEST
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM fixes")}
    assert rows[host]["status"] == "rejected"
    assert rows[host]["report"] == "Proposed before host fixes could run. Propose a fix again."
    assert rows[host]["decided_at"].endswith("Z")
    assert rows[container]["status"] == "proposed"
    assert (rows[old]["report"], rows[old]["decided_at"]) == ("r", "d")


def test_migration_33_adds_ran_out_to_fixes(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 32)
    fix = _fix(conn, _finding(conn), "failed", "d")
    assert migrate(conn) == LATEST
    assert conn.execute("SELECT ran_out FROM fixes WHERE id = ?", (fix,)).fetchone()[0] is None
    conn.execute("UPDATE fixes SET ran_out = 'actions' WHERE id = ?", (fix,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET ran_out = 'lunch' WHERE id = ?", (fix,))


def test_migration_34_adds_the_agent_outcome_to_fixes(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 33)
    fix = _fix(conn, _finding(conn), "done", "d")
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT agent_outcome, agent_reason FROM fixes WHERE id = ?", (fix,))
    assert tuple(row.fetchone()) == (None, None)
    for said in ("applied", "partly", "not_applied"):
        conn.execute("UPDATE fixes SET agent_outcome = ? WHERE id = ?", (said, fix))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET agent_outcome = 'mostly' WHERE id = ?", (fix,))


def test_migration_35_rebuilds_fixes_for_not_seen_keeping_every_row(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 34)
    done = _fix(conn, _finding(conn), "done", "d")
    waiting = _fix(conn, _finding(conn, "k2"), "waiting", "d")
    conn.execute(
        "UPDATE fixes SET verification = 'pending', ran_out = 'time', agent_outcome = 'applied', "
        "agent_reason = 'why', rollback_container = 'rb' WHERE id = ?",
        (done,),
    )
    conn.execute(
        "INSERT INTO fix_steps (fix_id, position, at, tool, input, output, ok) "
        "VALUES (?, 1, 'a', 'host_command', 'ls', 'Exit code 0.', 1)",
        (done,),
    )
    request = conn.execute(
        "INSERT INTO command_requests (fix_id, command, reason, as_root, source, created_at, "
        "timeout) VALUES (?, 'ls /root', 'r', 1, 'agent', 'c', 120)",
        (waiting,),
    ).lastrowid
    run = conn.execute(
        "INSERT INTO agent_runs (kind, fix_id, model, started_at) VALUES ('fix', ?, 'm', 's')",
        (done,),
    ).lastrowid
    conn.commit()
    before = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]
    requests = [dict(r) for r in conn.execute("SELECT * FROM command_requests")]

    assert migrate(conn) == LATEST

    after = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]
    assert [{k: v for k, v in r.items() if k != "verify_checks"} for r in after] == before
    assert [r["verify_checks"] for r in after] == [None, None]
    assert [dict(r) for r in conn.execute("SELECT * FROM command_requests")] == requests
    steps = conn.execute("SELECT fix_id, position FROM fix_steps").fetchall()
    assert [tuple(s) for s in steps] == [(done, 1)]
    assert conn.execute("SELECT fix_id FROM agent_runs WHERE id = ?", (run,)).fetchone()[0] == done
    assert conn.execute("SELECT name FROM sqlite_temp_master WHERE type='table'").fetchall() == []
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    indexes = {r["name"] for r in conn.execute("PRAGMA index_list(fixes)")}
    assert "fixes_live" in indexes
    assert {r["name"] for r in conn.execute("PRAGMA index_list(command_requests)")} >= {
        "command_requests_fix"
    }

    conn.execute(
        "UPDATE fixes SET verification = 'not_seen', verify_checks = 3 WHERE id = ?", (done,)
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET verify_checks = 4 WHERE id = ?", (done,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET verification = 'maybe' WHERE id = ?", (done,))
    with pytest.raises(sqlite3.IntegrityError):  # the live index still holds
        _fix(conn, 2, "approved")
    conn.execute("DELETE FROM fixes WHERE id = ?", (waiting,))
    assert (
        conn.execute("SELECT count(*) FROM command_requests WHERE id = ?", (request,)).fetchone()[0]
        == 0
    )


def test_migration_25_adds_the_two_reasons_and_keeps_existing_rows(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 24)
    finding = _finding(conn)
    fix = _fix(conn, finding, "rejected", "d")
    assert migrate(conn) == LATEST
    assert (
        conn.execute("SELECT reject_reason FROM fixes WHERE id = ?", (fix,)).fetchone()[0] is None
    )
    assert conn.execute("SELECT review_reason FROM findings").fetchone()[0] is None


def test_migration_26_keeps_fixes_and_steps(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 25)
    finding = _finding(conn)
    done = _fix(conn, finding, "done", "d")
    proposed = _fix(conn, _finding(conn, "k2"), "proposed")
    conn.execute(
        "UPDATE fixes SET rollback_policy = '{\"Name\": \"always\"}', reject_reason = 'why', "
        "approved_by = 'you', verification = 'verified', verified_at = 'v', "
        "rollback_container = 'rb', new_container_id = 'n' WHERE id = ?",
        (done,),
    )
    for position in (1, 2):
        conn.execute(
            "INSERT INTO fix_steps (fix_id, position, at, tool, input, output, ok) "
            "VALUES (?, ?, 'a', 'container_action', 'restart', 'ok', 1)",
            (done, position),
        )
    run = conn.execute(
        "INSERT INTO agent_runs (kind, fix_id, model, started_at) VALUES ('fix', ?, 'm', 's')",
        (done,),
    ).lastrowid
    conn.commit()
    before = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]
    before_cols = [r["name"] for r in conn.execute("PRAGMA table_info(fixes)")]
    before_indexes = {r["name"] for r in conn.execute("PRAGMA index_list(fixes)")}

    _only(conn, 26)  # this migration alone: later ones add columns of their own

    after = [dict(r) for r in conn.execute("SELECT * FROM fixes ORDER BY id")]
    assert after == before
    assert [r["name"] for r in conn.execute("PRAGMA table_info(fixes)")] == before_cols
    assert {r["name"] for r in conn.execute("PRAGMA index_list(fixes)")} == before_indexes
    steps = conn.execute("SELECT fix_id, position FROM fix_steps ORDER BY position").fetchall()
    assert [tuple(s) for s in steps] == [(done, 1), (done, 2)]
    assert conn.execute("SELECT fix_id FROM agent_runs WHERE id = ?", (run,)).fetchone()[0] == done
    assert conn.execute("SELECT name FROM sqlite_temp_master WHERE type='table'").fetchall() == []
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'fixes_live'").fetchone()[0]
    assert "'waiting'" in sql

    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (proposed,))
    with pytest.raises(sqlite3.IntegrityError):
        _fix(conn, 2, "approved")
    conn.execute(
        "INSERT INTO command_requests (fix_id, command, reason, as_root, source, created_at) "
        "VALUES (?, 'ls', 'r', 1, 'agent', 'c')",
        (proposed,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE command_requests SET state = 'x'")
    conn.execute("DELETE FROM fixes WHERE id = ?", (done,))
    assert conn.execute("SELECT count(*) FROM fix_steps").fetchone()[0] == 0
    assert conn.execute("SELECT fix_id FROM agent_runs").fetchone()[0] is None


def test_migration_29_adds_container_io_and_keeps_samples(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 28)
    conn.execute(
        "INSERT INTO container_metrics (container_id, res, ts, cpu_pct, mem_used, mem_limit) "
        "VALUES ('a', 0, 100, 5.0, 10, NULL)"
    )
    conn.commit()
    assert migrate(conn) == LATEST
    row = dict(conn.execute("SELECT * FROM container_metrics").fetchone())
    assert row == {
        "container_id": "a",
        "res": 0,
        "ts": 100,
        "cpu_pct": 5.0,
        "mem_used": 10,
        "mem_limit": None,
        "net_rx": None,
        "net_tx": None,
        "disk_read": None,
        "disk_write": None,
    }


def test_migration_30_marks_existing_runs_as_not_on_demand(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 29)
    conn.execute(
        "INSERT INTO agent_runs (kind, model, started_at) "
        "VALUES ('check', 'm', '2026-12-07T00:00:00Z')"
    )
    conn.commit()
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT kind, on_demand FROM agent_runs").fetchone()
    assert (row["kind"], row["on_demand"]) == ("check", 0)


def test_migration_31_adds_password_changed_at_and_keeps_the_admin(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 30)
    conn.execute(
        "INSERT INTO admin (id, username, display_name, password_hash, created_at) "
        "VALUES (1, 'admin', 'Admin', 'h', '2026-12-07T00:00:00+00:00')"
    )
    conn.commit()
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT username, password_changed_at FROM admin").fetchone()
    assert (row["username"], row["password_changed_at"]) == ("admin", None)


def test_migration_32_adds_access_tokens_and_their_uses(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 31)
    assert migrate(conn) == LATEST
    conn.execute(
        "INSERT INTO access_tokens (name, token_hash, scopes, created_at) "
        "VALUES ('laptop', 'h', 'read', '2026-12-09T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO access_token_uses (token_id, tool, at) VALUES (1, 'list_findings', 'x')"
    )
    conn.execute("DELETE FROM access_tokens")
    assert conn.execute("SELECT count(*) FROM access_token_uses").fetchone()[0] == 0


def test_migration_36_adds_web_settings_off(conn):
    row = conn.execute("SELECT enabled, searxng_url, trusted_sites FROM web_settings").fetchone()
    assert tuple(row) == (0, None, "[]")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO web_settings (id) VALUES (2)")


def test_migration_37_adds_currency_cached_price_and_reset_to_saved_settings(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 36)
    _ai_settings(conn, "")
    assert migrate(conn) == LATEST
    row = conn.execute("SELECT currency, price_cached, costs_since FROM ai_settings").fetchone()
    assert tuple(row) == ("USD", None, None)


def test_migration_38_adds_trace_settings_off(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 37)
    assert migrate(conn) == LATEST
    row = conn.execute(
        "SELECT enabled, destination, langfuse_region, capture_content, interval_minutes "
        "FROM trace_settings"
    ).fetchone()
    assert tuple(row) == (0, "langfuse", "eu", 1, 5)
