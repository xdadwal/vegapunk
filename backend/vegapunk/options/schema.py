"""Every tunable limit of Vegapunk: its key, type, default, bounds, unit and hint.

The defaults are the values the code used as constants; `Options` is one immutable set of
values, read as `options.<group>.<key>`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from types import MappingProxyType
from typing import Any, Literal

Type = Literal["int", "float", "bool", "duration", "str", "int_list"]

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86_400}
_DURATION = re.compile(r"\s*([0-9]{1,9})\s*([smhd])\s*")
MAX_LIST = 50


def parse_duration(raw: object) -> timedelta:
    """A duration from "15s", "30m", "6h", "30d", or a whole number of seconds."""
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return timedelta(seconds=raw)
    if isinstance(raw, str):
        m = _DURATION.fullmatch(raw)
        if m:
            return timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2)])
    raise ValueError("not a duration")


def format_duration(value: timedelta) -> str:
    """The duration in the largest unit that holds it whole: 1800 seconds is "30m"."""
    seconds = int(value.total_seconds())
    for unit, size in sorted(_UNITS.items(), key=lambda u: -u[1]):
        if seconds and seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _number(value: float) -> str:
    return f"{value:g}"


@dataclass(frozen=True)
class Option:
    key: str
    group: str
    type: Type
    default: Any
    hint: str
    min: Any = None
    max: Any = None
    unit: str | None = None
    env: str | None = None

    @property
    def name(self) -> str:
        return f"{self.group}.{self.key}"

    def _bounds(self) -> str:
        if self.type == "duration":
            return f"from {format_duration(self.min)} to {format_duration(self.max)}"
        return f"from {_number(self.min)} to {_number(self.max)}"

    def rule(self) -> str:
        """What a value must be, as the end of a sentence."""
        match self.type:
            case "int":
                return f"must be a whole number {self._bounds()}"
            case "float":
                return f"must be a number {self._bounds()}"
            case "bool":
                return "must be true or false"
            case "duration":
                return f"must be a duration {self._bounds()}, such as 30s, 15m, 6h or 30d"
            case "str":
                return f"must be text of at most {self.max} characters"
            case _:
                return (
                    f"must be a list of up to {MAX_LIST} whole numbers "
                    f"from {self.min} to {self.max}"
                )

    def coerce(self, raw: object) -> Any:
        """The value in its Python form, or ValueError with a sentence saying what it must be."""
        try:
            value = self._convert(raw)
        except (ValueError, TypeError, OverflowError):
            value = None
        if value is None:
            raise ValueError(f"Must {self.rule().removeprefix('must ')}.")
        return value

    def _convert(self, raw: object) -> Any:
        match self.type:
            case "int":
                if isinstance(raw, int) and not isinstance(raw, bool):
                    return raw if self.min <= raw <= self.max else None
            case "float":
                if isinstance(raw, int | float) and not isinstance(raw, bool):
                    value = float(raw)
                    if math.isfinite(value) and self.min <= value <= self.max:
                        return value
            case "bool":
                if isinstance(raw, bool):
                    return raw
            case "duration":
                if isinstance(raw, timedelta):
                    value = raw
                    if value.total_seconds() != int(value.total_seconds()):
                        return None
                else:
                    value = parse_duration(raw)
                return value if self.min <= value <= self.max else None
            case "str":
                if isinstance(raw, str) and len(raw) <= self.max:
                    raw.encode("utf-8")  # a lone surrogate cannot be stored
                    return raw
            case "int_list":
                if isinstance(raw, list | tuple) and len(raw) <= MAX_LIST:
                    ok = all(
                        isinstance(i, int) and not isinstance(i, bool) and self.min <= i <= self.max
                        for i in raw
                    )
                    return tuple(raw) if ok else None
        return None

    def json_value(self, value: Any) -> Any:
        """The value as the API gives it: durations in whole seconds, lists as lists."""
        if self.type == "duration":
            return int(value.total_seconds())
        if self.type == "int_list":
            return list(value)
        return value


def _s(n: int) -> timedelta:
    return timedelta(seconds=n)


def _m(n: int) -> timedelta:
    return timedelta(minutes=n)


def _h(n: int) -> timedelta:
    return timedelta(hours=n)


def _d(n: int) -> timedelta:
    return timedelta(days=n)


def _int(group, key, default, lo, hi, unit, hint, **kw) -> Option:
    return Option(key, group, "int", default, hint, lo, hi, unit, **kw)


def _dur(group, key, default, lo, hi, hint, **kw) -> Option:
    return Option(key, group, "duration", default, hint, lo, hi, "seconds", **kw)


TOKENS = 256, 65_536

# fmt: off
OPTIONS: tuple[Option, ...] = (
    # Chat: one answer in Agent chat.
    _int("chat", "max_steps", 8, 1, 50, "steps",
        "Model turns the agent may take for one chat answer. More lets it dig deeper; each "
        "turn is a request to the provider."),
    _int("chat", "max_lookups", 12, 1, 100, "lookups",
        "Tool calls (container status, logs, metrics, GitHub) the agent may make for one "
        "chat answer."),
    _dur("chat", "time_limit", _m(3), _s(10), _h(1),
        "How long one chat answer may run before it is stopped."),
    _int("chat", "max_tokens", 4096, *TOKENS, "tokens",
        "Most tokens the provider may write in one reply in chat."),
    # Checks: the daily check and each investigation.
    _int("checks", "max_steps", 10, 1, 50, "steps",
        "Model turns a check or investigation may take in each of its two phases (looking, "
        "then answering)."),
    _int("checks", "max_lookups", 20, 1, 100, "lookups",
        "Tool calls a check or investigation may make."),
    _dur("checks", "time_limit", _m(5), _s(10), _h(1),
        "How long a check or investigation may run, both phases together."),
    _int("checks", "max_tokens", 4096, *TOKENS, "tokens",
        "Most tokens the provider may write in one reply in a check or investigation."),
    _int("checks", "max_findings", 5, 1, 20, "findings",
        "Most findings one check may raise; the rest are dropped. The Checks prompt asks for "
        "at most 5; edit it on the Prompts page to match."),
    _int("checks", "min_evidence_line", 12, 1, 200, "characters",
        "Shortest log line, after its timestamp, kept as evidence. Shorter lines say too "
        "little."),
    # Investigations: checks started by a signal.
    _dur("investigations", "cooldown", _h(6), _m(1), _d(30),
        "After an investigation of a container or the host, how long before the same one is"
        " investigated again."),
    _dur("investigations", "backoff", _m(30), _m(1), _d(1),
        "After an investigation fails, how long before it is tried again."),
    _int("investigations", "daily_cap", 20, 0, 500, "investigations",
        "Most investigations in any 24 hours, across everything. 0 means none: signals "
        "still raise findings, but the agent does not look into them."),
    _dur("investigations", "clear_after", _m(30), _m(1), _d(1),
        "How long a signal must stay quiet before its open finding is marked resolved."),
    _dur("investigations", "review_quiet", _d(1), _s(0), _d(30),
        "After you mark a finding reviewed, how long the same signal stays quiet before it "
        "raises a new one."),
    # Rules: the cheap checks that decide when to investigate.
    _int("rules", "restarts", 3, 1, 100, "restarts",
        "Restarts within the restart window that count as a restart loop."),
    _dur("rules", "restart_window", _m(15), _m(1), _d(1),
        "The window in which restarts are counted for a restart loop."),
    _int("rules", "high_percent", 90, 1, 100, "percent",
        "CPU or memory use, in percent, that counts as high when it lasts for the sustain "
        "time."),
    _dur("rules", "sustain", _m(10), _m(1), _d(1),
        "How long CPU or memory must stay high before it raises a finding."),
    Option("coverage", "rules", "float", 0.8,
        "Share of the expected samples (0.1 to 1) that must be present before sustained high"
        " CPU or memory use is trusted.",
        0.1, 1.0, "share"),
    _int("rules", "disk_high_percent", 90, 1, 100, "percent",
        "Storage used, in percent, that raises a finding."),
    _dur("rules", "disk_horizon", _d(1), _h(1), _d(30),
        "Raise a finding if storage is on course to be full within this time."),
    _dur("rules", "disk_trend_window", _h(6), _m(30), _d(7),
        "How far back storage use is read to work out its trend."),
    _dur("rules", "disk_min_history", _h(2), _m(10), _d(7),
        "Least history needed before a storage trend is trusted."),
    Option("disk_min_slope", "rules", "float", 0.5,
        "Slowest growth, in percentage points an hour, that counts as storage filling up.",
        0.01, 100.0, "points an hour"),
    Option("disk_min_r2", "rules", "float", 0.8,
        "How closely (0 to 1, as R²) storage use must follow a straight line before its "
        "trend is trusted.",
        0.0, 1.0, "R²"),
    Option("clean_exit_codes", "rules", "int_list", (0, 130, 137, 143),
        "Exit codes that count as a clean stop, not a crash: 0 clean, 130 Ctrl-C, 137 "
        "killed, 143 stopped.",
        0, 255, "exit codes"),
    # Fixes: the executor of an approved fix.
    _int("fixes", "max_steps", 30, 1, 100, "steps",
        "Model turns the agent may take to carry out one approved fix."),
    _int("fixes", "max_actions", 15, 1, 50, "actions",
        "Most start, stop or restart actions in one fix."),
    _int("fixes", "max_reads", 20, 1, 100, "lookups",
        "Tool calls that only read (status, logs, metrics) in one fix."),
    _dur("fixes", "time_limit", _m(10), _s(30), _h(1),
        "How long one fix may run before it is stopped."),
    _dur("fixes", "tool_time_limit", _s(80), _s(10), _m(10),
        "How long one tool call in a fix may take. It must be more than twice the Docker "
        "stop timeout plus 20 seconds, so a slow stop or restart can finish; a lower value "
        "is raised to that."),
    _dur("fixes", "docker_stop_timeout", _s(30), _s(1), _m(5),
        "How long Docker waits for a container to stop before it kills it, in a stop or "
        "restart."),
    _dur("fixes", "host_command_timeout", _s(60), _s(5), _m(10),
        "How long one shell command of a host fix may run before it is stopped, with "
        "everything it started. A tool call in a host fix is given this plus 10 seconds."),
    _int("fixes", "max_tokens", 4096, *TOKENS, "tokens",
        "Most tokens the provider may write in one reply while carrying out a fix."),
    _dur("fixes", "verify_window", _m(10), _m(2), _m(60),
        "How long Vegapunk watches a finding's signal after a fix ends before it calls the "
        "fix verified. If the signal fires again in that time, the fix is not verified."),
    _dur("fixes", "rollback_keep", _h(24), _h(1), _d(14),
        "How long the stopped copy an update keeps for rollback stays after the fix is "
        "verified. It holds the old image and the container's own files until removed."),
    # Titles: naming a new conversation.
    Option("enabled", "titles", "bool", True,
        "Ask the provider for a short title after the first answer of a new conversation. "
        "Off, a conversation keeps its first question as its title."),
    _int("titles", "max_tokens", 256, 16, 4096, "tokens",
        "Most tokens the provider may write for a title. A title is a few words; the rest "
        "is room for a model that thinks first."),
    _dur("titles", "time_limit", _s(30), _s(5), _m(5),
        "How long naming a conversation may take before it is given up."),
    # Tools: what one tool call may return to the agent.
    _int("tools", "max_chars", 8000, 1000, 100_000, "characters",
        "Most characters one tool call returns to the agent. More shows it more, and costs "
        "more tokens."),
    _int("tools", "max_log_lines", 300, 10, 5000, "lines",
        "Most log lines the agent may read from a container in one call."),
    _int("tools", "max_log_bytes", 1_000_000, 10_000, 50_000_000, "bytes",
        "Most bytes of a container's output read from Docker in one log call, before the "
        "lines are picked."),
    _int("tools", "max_containers", 50, 1, 500, "containers",
        "Most containers listed to the agent in one call."),
    # Capture: how often the host is read, and how long data is kept.
    _dur("capture", "interval", _s(15), _s(1), _h(1),
        "How often the host and its containers are read. Applied at the next capture cycle."
        " VEGAPUNK_CAPTURE_INTERVAL, when set, wins over this.",
        env="VEGAPUNK_CAPTURE_INTERVAL"),
    _dur("capture", "raw_keep", _d(1), _h(1), _d(7),
        "How long every sample is kept. After that only 5-minute averages are kept."),
    _dur("capture", "rollup_keep", _d(30), _d(1), _d(365),
        "How long 5-minute averages, and removed containers, are kept."),
    _dur("capture", "restart_keep", _d(30), _d(1), _d(365),
        "How long container restarts are kept."),
    _dur("capture", "investigation_keep", _d(7), _d(1), _d(365),
        "How long the record of each investigation is kept."),
    _dur("capture", "finding_keep", _d(90), _d(1), _d(3650),
        "How long a resolved or reviewed finding is kept."),
    _dur("capture", "fix_keep", _d(90), _d(1), _d(3650),
        "How long a fix is kept after it ends."),
    _dur("capture", "run_keep", _d(14), _d(1), _d(90),
        "How long the record of each agent run — its tool calls, notes and token use — "
        "is kept."),
    # GitHub: release checks of linked repositories.
    _dur("github", "refresh_every", _h(6), _m(10), _d(7),
        "How often each linked repository's latest release is checked. Each check is one "
        "request to GitHub."),
    _int("github", "per_tick", 10, 1, 100, "repositories",
        "Most repositories checked in one pass (every 10 minutes), so a long list never "
        "bursts at GitHub."),
    # Sign-in.
    _dur("sign_in", "session_lifetime", _d(30), _h(1), _d(365),
        "How long a sign-in lasts before you must sign in again."),
    _int("sign_in", "max_failures", 5, 1, 100, "attempts",
        "Wrong passwords in a row before sign-in is locked for the lockout time."),
    _dur("sign_in", "lockout", _m(15), _m(1), _d(1),
        "How long sign-in stays locked after too many wrong passwords."),
)
# fmt: on

GROUPS: tuple[str, ...] = tuple(dict.fromkeys(o.group for o in OPTIONS))


class _Group:
    __slots__ = ("_name", "_values")

    def __init__(self, name: str, values: Mapping[str, Any]):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_values", MappingProxyType(dict(values)))

    def __getattr__(self, key: str) -> Any:
        try:
            return self._values[key]
        except KeyError:
            raise AttributeError(f"{self._name}.{key}") from None

    def __setattr__(self, key: str, value: Any) -> None:
        raise AttributeError("options are read-only")

    def __repr__(self) -> str:
        return f"{self._name}({dict(self._values)!r})"


class Options:
    """One immutable set of every option's value, read as `options.<group>.<key>`."""

    __slots__ = ("_values", "_groups")

    def __init__(self, values: Mapping[str, Any], options: tuple[Option, ...] = OPTIONS):
        missing = {o.name for o in options} - set(values)
        if missing:
            raise ValueError(f"missing options: {sorted(missing)}")
        values = {o.name: values[o.name] for o in options}
        groups: dict[str, dict[str, Any]] = {}
        for o in options:
            groups.setdefault(o.group, {})[o.key] = values[o.name]
        object.__setattr__(self, "_values", MappingProxyType(values))
        object.__setattr__(
            self, "_groups", MappingProxyType({g: _Group(g, v) for g, v in groups.items()})
        )

    @classmethod
    def defaults(cls, options: tuple[Option, ...] = OPTIONS) -> Options:
        return cls({o.name: o.default for o in options}, options)

    def __getattr__(self, group: str) -> _Group:
        try:
            return self._groups[group]
        except KeyError:
            raise AttributeError(group) from None

    def __setattr__(self, key: str, value: Any) -> None:
        raise AttributeError("options are read-only")

    def __getitem__(self, name: str) -> Any:
        return self._values[name]

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Options) and dict(self._values) == dict(other._values)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"Options({dict(self._values)!r})"

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)

    def replace(self, changes: Mapping[str, Any]) -> Options:
        return Options({**self._values, **changes})
