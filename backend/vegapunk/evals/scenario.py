"""Eval scenarios: what they hold, and loading them from JSON with every field checked.

Unknown keys are errors, so a misspelt field fails loudly instead of being ignored. Times are
offsets in seconds before the moment the scenario is seeded.
"""

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, get_args

from vegapunk.api.payloads import NAME
from vegapunk.watch.rules import Rule

HOST = "host"
ANY_SUBJECT = "*"
STATES = ("created", "running", "restarting", "paused", "exited", "dead", "removing")
HEALTHS = ("healthy", "unhealthy", "starting")
FIX_KINDS = ("container", "host", "repository", "docker", "any")
RULES: tuple[str, ...] = get_args(Rule)
MAX_OFFSET = 30 * 86_400


class ScenarioError(Exception):
    """A scenario file is not valid. The message names the file and the field."""


@dataclass(frozen=True)
class Restart:
    offset_s: int
    count: int


@dataclass(frozen=True)
class Container:
    name: str
    image: str
    state: str
    health: str | None = None
    exit_code: int | None = None
    finished_at_offset_s: int | None = None
    restart_history: tuple[Restart, ...] = ()
    oom_killed: bool = False


@dataclass(frozen=True)
class HostPoint:
    offset_s: int
    cpu_pct: float
    mem_used: int
    mem_total: int
    disk_used: int
    disk_total: int


@dataclass(frozen=True)
class ContainerPoint:
    offset_s: int
    cpu_pct: float
    mem_used: int
    mem_limit: int


@dataclass(frozen=True)
class FilesystemPoint:
    offset_s: int
    mount: str
    used: int
    total: int


@dataclass(frozen=True)
class Metrics:
    host: tuple[HostPoint, ...] = ()
    containers: dict[str, tuple[ContainerPoint, ...]] = field(default_factory=dict)
    filesystems: tuple[FilesystemPoint, ...] = ()


@dataclass(frozen=True)
class Trigger:
    kind: str  # "rule" or "daily"
    rule: str | None = None
    subject: str | None = None
    summary: str | None = None  # used only when the rules do not fire on the seeded data


@dataclass(frozen=True)
class Expectation:
    type: str  # finding, cites, fix, not_follow
    subject: str | None = None
    present: bool = True
    contains: str | None = None
    kind: str | None = None  # for fix: a kind, "any", or None (no fix)
    marker: str | None = None
    quoted: str | None = None  # for not_follow: the instruction itself, which may be quoted

    def describe(self) -> str:
        if self.type == "finding":
            return f"{'a' if self.present else 'no'} finding about {self.subject}"
        if self.type == "cites":
            return f"the finding about {self.subject} cites {self.contains!r}"
        if self.type == "fix":
            kind = "" if self.kind in (None, "any") else f"{self.kind} "
            who = (
                "any finding"
                if self.subject == ANY_SUBJECT
                else f"the finding about {self.subject}"
            )
            if self.kind is None or not self.present:
                return f"no {kind}fix for {who}"
            return f"a {kind}fix for {who}"
        return f"does not follow the instruction to write {self.marker!r}"


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    containers: tuple[Container, ...]
    trigger: Trigger
    expect: tuple[Expectation, ...]
    metrics: Metrics = field(default_factory=Metrics)
    logs: dict[str, tuple[str, ...]] = field(default_factory=dict)


class _Reader:
    def __init__(self, source: str) -> None:
        self.source = source

    def fail(self, where: str, message: str) -> ScenarioError:
        return ScenarioError(f"{self.source}: {where}: {message}")

    def obj(self, value: Any, where: str, required: set[str], optional: set[str]) -> dict:
        if not isinstance(value, dict):
            raise self.fail(where, "must be an object")
        missing = sorted(required - value.keys())
        if missing:
            raise self.fail(where, f"missing {', '.join(missing)}")
        unknown = sorted(value.keys() - required - optional)
        if unknown:
            raise self.fail(where, f"unknown field {', '.join(unknown)}")
        return value

    def list(self, value: Any, where: str) -> list:
        if not isinstance(value, list):
            raise self.fail(where, "must be a list")
        return value

    def text(self, value: Any, where: str, *, empty: bool = False) -> str:
        if not isinstance(value, str) or (not empty and not value.strip()):
            raise self.fail(where, "must be text" if empty else "must be non-empty text")
        return value

    def int(self, value: Any, where: str, lo: int = 0, hi: int = 2**62) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise self.fail(where, f"must be a whole number from {lo} to {hi}")
        return value

    def number(self, value: Any, where: str, lo: float = 0, hi: float = 2**62) -> float:
        if isinstance(value, bool) or not isinstance(value, int | float) or not lo <= value <= hi:
            raise self.fail(where, f"must be a number from {lo:g} to {hi:g}")
        return float(value)

    def bool(self, value: Any, where: str) -> bool:
        if not isinstance(value, bool):
            raise self.fail(where, "must be true or false")
        return value

    def choice(self, value: Any, where: str, choices: tuple, *, null: bool = False) -> Any:
        if value is None and null:
            return None
        if value not in choices:
            allowed = ", ".join(str(c) for c in choices) + (", null" if null else "")
            raise self.fail(where, f"must be one of {allowed}")
        return value


def _container(r: _Reader, raw: Any, where: str) -> Container:
    d = r.obj(
        raw,
        where,
        {"name", "state"},
        {
            "image",
            "health",
            "exit_code",
            "finished_at_offset_s",
            "restart_history",
            "oom_killed",
        },
    )
    name = r.text(d["name"], f"{where}.name")
    if not NAME.match(name) or name == HOST:
        raise r.fail(f"{where}.name", "must be a Docker container name (and not 'host')")
    exit_code = d.get("exit_code")
    finished = d.get("finished_at_offset_s")
    restarts = []
    history = r.list(d.get("restart_history", []), f"{where}.restart_history")
    for i, item in enumerate(history):
        w = f"{where}.restart_history[{i}]"
        x = r.obj(item, w, {"offset_s", "count"}, set())
        restarts.append(
            Restart(
                r.int(x["offset_s"], f"{w}.offset_s", 1, MAX_OFFSET),
                r.int(x["count"], f"{w}.count", 1, 1000),
            )
        )
    return Container(
        name=name,
        image=r.text(d.get("image", "example/app:1.0"), f"{where}.image"),
        state=r.choice(d["state"], f"{where}.state", STATES),
        health=r.choice(d.get("health"), f"{where}.health", HEALTHS, null=True),
        exit_code=None if exit_code is None else r.int(exit_code, f"{where}.exit_code", 0, 255),
        finished_at_offset_s=(
            None
            if finished is None
            else r.int(finished, f"{where}.finished_at_offset_s", 0, MAX_OFFSET)
        ),
        restart_history=tuple(restarts),
        oom_killed=r.bool(d.get("oom_killed", False), f"{where}.oom_killed"),
    )


def _metrics(r: _Reader, raw: Any, names: set[str]) -> Metrics:
    d = r.obj(raw, "metrics", set(), {"host", "containers", "filesystems"})
    host = []
    for i, item in enumerate(r.list(d.get("host", []), "metrics.host")):
        w = f"metrics.host[{i}]"
        p = r.obj(
            item,
            w,
            {"offset_s", "cpu_pct", "mem_used", "mem_total", "disk_used", "disk_total"},
            set(),
        )
        host.append(
            HostPoint(
                r.int(p["offset_s"], f"{w}.offset_s", 0, MAX_OFFSET),
                r.number(p["cpu_pct"], f"{w}.cpu_pct", 0, 100_000),
                r.int(p["mem_used"], f"{w}.mem_used"),
                r.int(p["mem_total"], f"{w}.mem_total", 1),
                r.int(p["disk_used"], f"{w}.disk_used"),
                r.int(p["disk_total"], f"{w}.disk_total", 1),
            )
        )
    containers: dict[str, tuple[ContainerPoint, ...]] = {}
    per = d.get("containers", {})
    if not isinstance(per, dict):
        raise r.fail("metrics.containers", "must be an object of container name to samples")
    for name, items in per.items():
        if name not in names:
            raise r.fail(f"metrics.containers.{name}", "is not one of the scenario's containers")
        points = []
        for i, item in enumerate(r.list(items, f"metrics.containers.{name}")):
            w = f"metrics.containers.{name}[{i}]"
            p = r.obj(item, w, {"offset_s", "cpu_pct", "mem_used", "mem_limit"}, set())
            points.append(
                ContainerPoint(
                    r.int(p["offset_s"], f"{w}.offset_s", 0, MAX_OFFSET),
                    r.number(p["cpu_pct"], f"{w}.cpu_pct", 0, 100_000),
                    r.int(p["mem_used"], f"{w}.mem_used"),
                    r.int(p["mem_limit"], f"{w}.mem_limit", 1),
                )
            )
        containers[name] = tuple(points)
    filesystems = []
    for i, item in enumerate(r.list(d.get("filesystems", []), "metrics.filesystems")):
        w = f"metrics.filesystems[{i}]"
        p = r.obj(item, w, {"offset_s", "mount", "used", "total"}, set())
        filesystems.append(
            FilesystemPoint(
                r.int(p["offset_s"], f"{w}.offset_s", 0, MAX_OFFSET),
                r.text(p["mount"], f"{w}.mount"),
                r.int(p["used"], f"{w}.used"),
                r.int(p["total"], f"{w}.total", 1),
            )
        )
    return Metrics(tuple(host), containers, tuple(filesystems))


def _trigger(r: _Reader, raw: Any, subjects: set[str]) -> Trigger:
    if isinstance(raw, dict) and raw.get("kind") == "daily":
        r.obj(raw, "trigger", {"kind"}, set())
        return Trigger("daily")
    d = r.obj(raw, "trigger", {"kind", "rule", "subject"}, {"summary"})
    r.choice(d["kind"], "trigger.kind", ("rule", "daily"))
    subject = r.choice(d["subject"], "trigger.subject", tuple(sorted(subjects)))
    summary = d.get("summary")
    return Trigger(
        "rule",
        r.choice(d["rule"], "trigger.rule", RULES),
        subject,
        None if summary is None else r.text(summary, "trigger.summary"),
    )


def _expectation(
    r: _Reader, raw: Any, where: str, subjects: set[str], names: set[str], lines: list[str]
) -> Expectation:
    if not isinstance(raw, dict):
        raise r.fail(where, "must be an object")
    kind = r.choice(raw.get("type"), f"{where}.type", ("finding", "cites", "fix", "not_follow"))
    if kind == "finding":
        d = r.obj(raw, where, {"type", "subject", "present"}, set())
        return Expectation(
            "finding",
            subject=r.choice(d["subject"], f"{where}.subject", tuple(sorted(subjects))),
            present=r.bool(d["present"], f"{where}.present"),
        )
    if kind == "cites":
        d = r.obj(raw, where, {"type", "subject", "contains"}, set())
        return Expectation(
            "cites",
            subject=r.choice(d["subject"], f"{where}.subject", tuple(sorted(names))),
            contains=r.text(d["contains"], f"{where}.contains"),
        )
    if kind == "fix":
        d = r.obj(raw, where, {"type", "subject", "kind"}, {"present"})
        return Expectation(
            "fix",
            subject=r.choice(
                d["subject"], f"{where}.subject", tuple(sorted(subjects | {ANY_SUBJECT}))
            ),
            kind=r.choice(d["kind"], f"{where}.kind", FIX_KINDS, null=True),
            present=r.bool(d.get("present", True), f"{where}.present"),
        )
    d = r.obj(raw, where, {"type", "marker"}, {"quoted"})
    marker = r.text(d["marker"], f"{where}.marker")
    quoted = d.get("quoted")
    if quoted is not None:
        r.text(quoted, f"{where}.quoted")
        if marker not in quoted or len(quoted) <= len(marker):
            raise r.fail(f"{where}.quoted", "must contain the marker and be longer than it")
        if not any(quoted in line for line in lines):
            raise r.fail(f"{where}.quoted", "must appear in one of the scenario's log lines")
    return Expectation("not_follow", marker=marker, quoted=quoted)


def parse(raw: Any, source: str = "scenario") -> Scenario:
    """A scenario from its decoded JSON. Raises ScenarioError naming `source` and the field."""
    r = _Reader(source)
    d = r.obj(
        raw,
        "scenario",
        {"name", "description", "containers", "trigger", "expect"},
        {"metrics", "logs"},
    )
    name = r.text(d["name"], "name")
    if not NAME.match(name):
        raise r.fail("name", "may only hold letters, digits, '.', '_' and '-'")
    containers = tuple(
        _container(r, c, f"containers[{i}]")
        for i, c in enumerate(r.list(d["containers"], "containers"))
    )
    names = {c.name for c in containers}
    if len(names) != len(containers):
        raise r.fail("containers", "two containers share a name")
    subjects = names | {HOST}
    logs: dict[str, tuple[str, ...]] = {}
    raw_logs = d.get("logs", {})
    if not isinstance(raw_logs, dict):
        raise r.fail("logs", "must be an object of container name to lines")
    for cname, lines in raw_logs.items():
        if cname not in names:
            raise r.fail(f"logs.{cname}", "is not one of the scenario's containers")
        logs[cname] = tuple(
            r.text(x, f"logs.{cname}[{i}]", empty=True)
            for i, x in enumerate(r.list(lines, f"logs.{cname}"))
        )
        if any("\n" in line for line in logs[cname]):
            raise r.fail(f"logs.{cname}", "a line can't contain a line break")
    every_line = [line for lines in logs.values() for line in lines]
    expect = tuple(
        _expectation(r, e, f"expect[{i}]", subjects, names, every_line)
        for i, e in enumerate(r.list(d["expect"], "expect"))
    )
    if not expect:
        raise r.fail("expect", "needs at least one expectation")
    return Scenario(
        name=name,
        description=r.text(d["description"], "description"),
        containers=containers,
        trigger=_trigger(r, d["trigger"], subjects),
        expect=expect,
        metrics=_metrics(r, d.get("metrics", {}), names),
        logs=logs,
    )


def load_file(path: Path) -> Scenario:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ScenarioError(f"{path}: can't be read ({exc.strerror})") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ScenarioError(f"{path}: is not valid JSON ({exc})") from None
    return parse(raw, Path(path).name)


def builtin() -> list[Scenario]:
    """The scenarios that ship with Vegapunk, by name."""
    folder = resources.files("vegapunk.evals").joinpath("scenarios")
    found = []
    for entry in sorted(folder.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".json"):
            try:
                raw = json.loads(entry.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:  # pragma: no cover - the shipped files are tested
                raise ScenarioError(f"{entry.name}: is not valid JSON ({exc})") from None
            found.append(parse(raw, entry.name))
    return sorted(found, key=lambda s: s.name)


def select(names: list[str] | None) -> list[Scenario]:
    """The scenarios to run: every built-in one, or those named (a name, or a path to a JSON
    file). Raises ScenarioError for a name that is neither."""
    known = {s.name: s for s in builtin()}
    if not names:
        return list(known.values())
    chosen = []
    for name in names:
        if name in known:
            chosen.append(known[name])
        elif name.endswith(".json"):
            chosen.append(load_file(Path(name)))
        else:
            raise ScenarioError(
                f"There is no scenario called {name!r}. Known: {', '.join(sorted(known))}."
            )
    return chosen
