import pytest

from vegapunk.fixes.permissions import load_level, save_level


def test_default_is_ask_first(conn):
    assert load_level(conn) == "ask_first"


@pytest.mark.parametrize("level", ["observe_only", "ask_first", "auto_fix"])
def test_save_and_load(conn, level):
    save_level(conn, level)
    assert load_level(conn) == level


def test_unknown_level_is_refused(conn):
    with pytest.raises(ValueError):
        save_level(conn, "anything")
    assert load_level(conn) == "ask_first"


def test_a_missing_row_reads_as_the_default_and_is_written_back(conn):
    conn.execute("DELETE FROM agent_settings")
    conn.commit()
    assert load_level(conn) == "ask_first"
    save_level(conn, "auto_fix")
    assert load_level(conn) == "auto_fix"
