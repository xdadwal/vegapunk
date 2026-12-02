import tomllib
from datetime import timedelta

import pytest

from vegapunk.options import OPTIONS, Options
from vegapunk.options.schema import Option
from vegapunk.options.toml_file import InvalidFile, read, render, write

HOSTILE = [
    "",
    'quote " and \\ backslash',
    "line\nbreak\r\n and tab\t",
    "\nleading newline",
    "'''triple single'''",
    '"""triple double"""',
    "unicode: café, 日本語, emoji 🚀, ẞ",
    "controls: \x00 \x01 \x1f \x7f \b \f",
    "# not a comment",
    "key = value",
    "[table]",
    "\\u0041 not an escape",
    "x" * 20_000,
]

TEXT = (
    Option(key="text", group="extra", type="str", default="", hint="Text.", max=50_000),
    *OPTIONS,
)


def test_render_comments_every_default_with_its_hint(tmp_path):
    path = tmp_path / "vegapunk.toml"
    write(path, {})
    text = path.read_text()
    assert text.startswith("# ")
    assert "picks up a change" in text and "Secrets are not kept here" in text
    for o in OPTIONS:
        assert f"[{o.group}]" in text
        assert f"\n# {o.key} = " in text
        assert f"\n{o.key} = " not in text
        assert o.hint.split()[0] in text
    assert '# cooldown = "6h"' in text
    assert "# clean_exit_codes = [0, 130, 137, 143]" in text
    assert "# coverage = 0.8" in text
    assert "# enabled = true" in text
    parsed = read(path)
    assert parsed.values == {} and parsed.warnings == [] and parsed.extra == {}


def test_hint_lines_sit_above_their_option(tmp_path):
    path = tmp_path / "vegapunk.toml"
    write(path, {"investigations.daily_cap": 3})
    lines = path.read_text().splitlines()
    i = lines.index("daily_cap = 3")
    hint = next(o.hint for o in OPTIONS if o.name == "investigations.daily_cap")
    assert lines[i - 1].startswith("# ") and lines[i - 1][2:] in hint


def test_only_values_that_differ_are_uncommented(tmp_path):
    path = tmp_path / "vegapunk.toml"
    write(
        path,
        {
            "investigations.daily_cap": 0,
            "rules.coverage": 1.0,
            "chat.time_limit": timedelta(seconds=10),
            "titles.enabled": False,
            "rules.clean_exit_codes": (),
            "chat.max_steps": 8,  # the default: commented
        },
    )
    text = path.read_text()
    assert "\ndaily_cap = 0\n" in text
    assert "\ncoverage = 1.0\n" in text
    assert '\ntime_limit = "10s"\n' in text
    assert "\nenabled = false\n" in text
    assert "\nclean_exit_codes = []\n" in text
    assert "\n# max_steps = 8\n" in text
    assert read(path).values == {
        "investigations.daily_cap": 0,
        "rules.coverage": 1.0,
        "chat.time_limit": timedelta(seconds=10),
        "titles.enabled": False,
        "rules.clean_exit_codes": (),
    }


def test_every_default_survives_a_round_trip(tmp_path):
    path = tmp_path / "vegapunk.toml"
    defaults = Options.defaults().as_dict()
    text = render(defaults, {}, force=True)
    path.write_text(text)
    assert read(path).values == defaults


@pytest.mark.parametrize("value", HOSTILE)
def test_hostile_strings_round_trip(tmp_path, value):
    path = tmp_path / "vegapunk.toml"
    write(path, {"extra.text": value}, options=TEXT)
    got = read(path, options=TEXT)
    assert got.values.get("extra.text", "") == value
    assert got.warnings == []


def test_hostile_unknown_keys_round_trip(tmp_path):
    path = tmp_path / "vegapunk.toml"
    extra = {
        "top": "level",
        "chat": {"odd key": HOSTILE[1], "nested": {"a": [1, 2.5, True, "x"]}},
        "elsewhere": {"list": [{"a": 1}], "n": -3},
    }
    write(path, {"chat.max_steps": 9}, extra)
    got = read(path)
    assert got.values == {"chat.max_steps": 9}
    assert got.extra == extra
    assert len(got.warnings) == 4


def test_a_lone_surrogate_cannot_be_written(tmp_path):
    with pytest.raises(ValueError):
        write(tmp_path / "v.toml", {}, {"x": "\ud800"})


def test_unknown_keys_are_warned_with_their_line(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("[chat]\nmax_steps = 9\nmax_stepz = 2\n\n[nope]\na = 1\n")
    got = read(path)
    assert got.values == {"chat.max_steps": 9}
    assert got.extra == {"chat": {"max_stepz": 2}, "nope": {"a": 1}}
    assert got.warnings == [
        "Line 3: chat.max_stepz isn't a Vegapunk setting. It is kept but not used.",
        "Line 5: nope isn't a Vegapunk setting. It is kept but not used.",
    ]


def test_dotted_keys_are_read(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text('chat.time_limit = "1m"\n')
    assert read(path).values == {"chat.time_limit": timedelta(minutes=1)}


def test_bad_toml_names_the_line(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("[chat]\nmax_steps = 9\nmax_lookups = = 3\n")
    with pytest.raises(InvalidFile, match=r"^Line 3, column \d+: the file isn't valid TOML \("):
        read(path)


def test_wrong_type_names_the_line(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text('[chat]\nmax_steps = "nine"\n\n[rules]\ncoverage = 5\n')
    with pytest.raises(InvalidFile) as e:
        read(path)
    assert str(e.value) == (
        "Line 2: chat.max_steps must be a whole number from 1 to 50. "
        "Line 5: rules.coverage must be a number from 0.1 to 1."
    )


def test_a_group_that_is_not_a_table_is_an_error(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("chat = 5\n")
    with pytest.raises(InvalidFile, match="^Line 1: chat must be a table"):
        read(path)


def test_an_error_without_a_line(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("[chat]\nmax_steps = 9\n")
    path.write_text('chat = { max_steps = "x" }\n')
    with pytest.raises(InvalidFile, match="^chat.max_steps must be"):
        read(path)


def test_end_of_document_error(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text('[chat]\nmax_steps = "9')
    with pytest.raises(InvalidFile, match="isn't valid TOML"):
        read(path)


def test_not_utf8(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_bytes(b'[chat]\nx = "\xff"\n')
    with pytest.raises(InvalidFile, match="UTF-8"):
        read(path)


def test_a_byte_order_mark_is_accepted(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_bytes(b"\xef\xbb\xbf[investigations]\ndaily_cap = 7\n")
    assert read(path).values["investigations.daily_cap"] == 7


def test_too_large(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("# " + "x" * 1_100_000)
    with pytest.raises(InvalidFile, match="larger than 1 MB"):
        read(path)


def test_written_file_is_valid_toml_with_datetimes_kept(tmp_path):
    path = tmp_path / "vegapunk.toml"
    path.write_text("when = 2026-12-02T10:00:00Z\nday = 2026-12-02\nat = 10:00:00\n")
    got = read(path)
    write(path, {}, got.extra)
    assert read(path).extra == got.extra
    assert tomllib.loads(path.read_text())["when"] == got.extra["when"]
