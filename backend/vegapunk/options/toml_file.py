"""Reading and writing `vegapunk.toml`: stdlib `tomllib` reads, the small writer below writes.

Only values that differ from their default are written as `key = value`; every other option is
written commented, as `# key = default`, under its hint. Keys Vegapunk does not know are kept.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import textwrap
import tomllib
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from vegapunk.options.schema import GROUPS, OPTIONS, Option, check_together, format_duration

MAX_BYTES = 1_000_000

HEADER = """\
# Vegapunk settings: the limits of Vegapunk and of its agent.
#
# Settings > Limits edits this file, and so can you: Vegapunk picks up a change
# within a few seconds, without a restart. If the file has a mistake, Vegapunk
# keeps the last good values and Settings shows the error.
#
# Each option is listed with what it does. A line starting with "#" is a comment:
# an option left commented keeps its default, shown after it. Remove the "#" and
# change the value to set it. Durations take a unit: 15s, 30m, 6h, 30d.
#
# Secrets are not kept here: the API key, the GitHub token and the admin account
# stay in Vegapunk's database, and the agent's prompts are on the Prompts page.
"""

UNKNOWN = "# Not a Vegapunk setting: kept as it was, but not used."
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_DECODE_AT = re.compile(r"^(.*) \(at line (\d+), column (\d+)\)$", re.S)
_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


class InvalidFile(Exception):
    """The file cannot be used; the message is a sentence for the page, with the line if known."""


class Parsed(NamedTuple):
    values: dict[str, Any]  # option name -> value, only for options the file sets
    warnings: list[str]
    extra: dict[str, Any]  # what the file holds that is not an option, kept for rewrites


# --- reading -------------------------------------------------------------------------------


def read(path: Path, options: tuple[Option, ...] = OPTIONS) -> Parsed:
    with open(path, "rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InvalidFile("The settings file is larger than 1 MB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidFile("The settings file isn't valid UTF-8 text.") from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise InvalidFile(_decode_error(str(e))) from None
    return _parse(data, text, options)


def _decode_error(message: str) -> str:
    m = _DECODE_AT.match(message)
    if m:
        what = m.group(1)
        what = what[:1].lower() + what[1:]
        return f"Line {m.group(2)}, column {m.group(3)}: the file isn't valid TOML ({what})."
    return f"The file isn't valid TOML ({message})."


def _parse(data: dict[str, Any], text: str, options: tuple[Option, ...]) -> Parsed:
    by_group: dict[str, dict[str, Option]] = {}
    for o in options:
        by_group.setdefault(o.group, {})[o.key] = o
    values: dict[str, Any] = {}
    warnings: list[str] = []
    errors: list[str] = []
    extra: dict[str, Any] = {}
    for name, content in data.items():
        known = by_group.get(name)
        if known is None:
            extra[name] = content
            warnings.append(_at(text, name, None, f"{name} {_NOT_OURS}"))
            continue
        if not isinstance(content, dict):
            errors.append(_at(text, name, None, f"{name} must be a table, such as [{name}]."))
            continue
        for key, value in content.items():
            option = known.get(key)
            if option is None:
                extra.setdefault(name, {})[key] = value
                warnings.append(_at(text, name, key, f"{name}.{key} {_NOT_OURS}"))
                continue
            try:
                values[option.name] = option.coerce(value)
            except ValueError:
                errors.append(_at(text, name, key, f"{option.name} {option.rule()}."))
    if not errors:
        together = check_together({o.name: o.default for o in options} | values)
        for name, message in together.items():
            group, key = name.split(".", 1)
            errors.append(_at(text, group, key, f"{name}: {message}"))
    if errors:
        raise InvalidFile(" ".join(errors))
    return Parsed(values, warnings, extra)


_NOT_OURS = "isn't a Vegapunk setting. It is kept but not used."


def _key_pattern(key: str) -> str:
    k = re.escape(key)
    return rf"(?:{k}|\"{k}\"|'{k}')"


def _line_of(text: str, group: str, key: str | None) -> int | None:
    """The line that sets `group.key` (or starts `group`), found by a plain scan."""
    g = _key_pattern(group)
    header = re.compile(rf"\s*\[\s*{g}\s*\]")
    any_header = re.compile(r"\s*\[")
    if key is None:
        top = re.compile(rf"\s*{g}\s*[=.]")
    else:
        top = re.compile(rf"\s*{g}\s*\.\s*{_key_pattern(key)}\s*=")
        inside = re.compile(rf"\s*{_key_pattern(key)}\s*=")
    section: bool | None = None  # None: before any table
    for n, line in enumerate(text.splitlines(), 1):
        if header.match(line):
            if key is None:
                return n
            section = True
        elif any_header.match(line):
            section = False
        elif section is None and top.match(line):
            return n
        elif section and key is not None and inside.match(line):
            return n
    return None


def _at(text: str, group: str, key: str | None, sentence: str) -> str:
    n = _line_of(text, group, key)
    return f"Line {n}: {sentence}" if n else sentence


# --- writing -------------------------------------------------------------------------------


def _string(s: str) -> str:
    out = []
    for ch in s:
        code = ord(ch)
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04X}")
        elif 0xD800 <= code <= 0xDFFF:
            raise ValueError("text holds a lone surrogate")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _key(k: str) -> str:
    return k if _BARE_KEY.fullmatch(k) else _string(k)


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "nan"
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        return repr(v)
    if isinstance(v, str):
        return _string(v)
    if isinstance(v, timedelta):
        return _string(format_duration(v))
    if isinstance(v, datetime | date | time):
        return v.isoformat()
    if isinstance(v, list | tuple):
        return "[" + ", ".join(_value(i) for i in v) + "]"
    if isinstance(v, dict):
        if not v:
            return "{}"
        return "{ " + ", ".join(f"{_key(k)} = {_value(i)}" for k, i in v.items()) + " }"
    raise ValueError(f"cannot write a {type(v).__name__}")


def render(
    values: dict[str, Any],
    extra: dict[str, Any] | None = None,
    *,
    force: bool = False,
    options: tuple[Option, ...] = OPTIONS,
) -> str:
    """The file's text. `force` writes every value given, even one equal to its default."""
    extra = extra or {}
    groups = tuple(dict.fromkeys(o.group for o in options)) if options is not OPTIONS else GROUPS
    lines = HEADER.splitlines()
    loose = {k: v for k, v in extra.items() if k not in groups and not isinstance(v, dict)}
    for k, v in loose.items():
        lines += ["", UNKNOWN, f"{_key(k)} = {_value(v)}"]
    for group in groups:
        lines += ["", f"[{group}]"]
        for o in (o for o in options if o.group == group):
            lines.append("")
            lines += ["# " + line for line in textwrap.wrap(o.hint, 88)]
            if o.name in values and (force or values[o.name] != o.default):
                lines.append(f"{o.key} = {_value(values[o.name])}")
            else:
                lines.append(f"# {o.key} = {_value(o.default)}")
        for k, v in (extra.get(group) or {}).items():
            lines += ["", UNKNOWN, f"{_key(k)} = {_value(v)}"]
    for name, table in extra.items():
        if name in groups or not isinstance(table, dict):
            continue
        lines += ["", UNKNOWN, f"[{_key(name)}]"]
        lines += [f"{_key(k)} = {_value(v)}" for k, v in table.items()]
    return "\n".join(lines) + "\n"


def write(
    path: Path,
    values: dict[str, Any],
    extra: dict[str, Any] | None = None,
    *,
    options: tuple[Option, ...] = OPTIONS,
) -> None:
    """Write the file atomically: a temporary file in the same folder, then a rename."""
    data = render(values, extra, options=options).encode("utf-8")
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
