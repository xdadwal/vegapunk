"""The one current set of options, kept in step with `vegapunk.toml`.

`current()` looks at the file's modification time at most every two seconds and reloads it
when it changed. A file that cannot be used keeps the last good values and records the error,
which the page shows; saving from the page is refused until the file is fixed or overwritten.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from vegapunk.options.schema import OPTIONS, Options, check_together
from vegapunk.options.toml_file import InvalidFile, read, write

log = logging.getLogger(__name__)

CHECK_EVERY = 2.0  # seconds between looks at the file
STALE = "The settings file changed since you opened this page. Reload to see it."


class InvalidOptions(Exception):
    """Some changes were refused; `errors` maps each option's name to a sentence."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


class StaleFile(Exception):
    """The save was refused because of the file's state; the message says why."""

    def __init__(self, message: str = STALE):
        super().__init__(message)


class BrokenFile(StaleFile):
    """The file has an error, so the page's changes cannot be merged into it."""


class OptionStore:
    def __init__(
        self,
        path: Path,
        env: Mapping[str, str] = os.environ,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.Lock()
        self._env_warnings: list[str] = []
        self._env = self._read_env(env)
        self._explicit: dict[str, Any] = {}  # what the last good file set
        self._extra: dict[str, Any] = {}
        self._warnings: list[str] = []
        self._error: str | None = None
        self._seen: tuple[int, int, int] | None = None  # mtime, size, inode of the file read
        self._mtime: int | None = None
        self._version: str | None = None
        self._checked = clock()
        self._current = self._build()
        if not self.path.exists():
            write(self.path, {})
        with self._lock:
            self._refresh(force=True)

    def _read_env(self, env: Mapping[str, str]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for o in OPTIONS:
            raw = (env.get(o.env) or "").strip() if o.env else ""
            if not raw:
                continue
            try:
                seconds = int(raw, 10) if raw.isascii() else None
            except ValueError:
                seconds = None
            if seconds is None:
                self._env_warnings.append(
                    f"{o.env} is ignored: it must be a whole number of seconds."
                )
                continue
            lo, hi = int(o.min.total_seconds()), int(o.max.total_seconds())
            used = min(max(seconds, lo), hi)
            if used != seconds:
                # Still locked: the environment overrides the file, so the page must not edit it.
                self._env_warnings.append(
                    f"{o.env} is {seconds} seconds; {used} is used, the nearest allowed value."
                )
            found[o.name] = o.coerce(used)
        return found

    def _build(self) -> Options:
        return Options.defaults().replace({**self._explicit, **self._env})

    # --- reading ---------------------------------------------------------------------------

    def current(self) -> Options:
        """The options in effect now. Never raises: a bad file keeps the last good values.

        Never waits: while a check isn't due, or a save holds the lock, it returns the values
        it has (one reference read, which is atomic).
        """
        if self._clock() - self._checked < CHECK_EVERY:
            return self._current
        if not self._lock.acquire(blocking=False):
            return self._current
        try:
            if self._clock() - self._checked >= CHECK_EVERY:
                self._refresh()
            return self._current
        finally:
            self._lock.release()

    def _refresh(self, force: bool = False) -> None:
        self._checked = self._clock()
        try:
            try:
                st = os.stat(self.path)
            except FileNotFoundError:
                write(self.path, {})
                log.info("vegapunk.toml was missing; wrote one with the defaults.")
                st = os.stat(self.path)
            seen = (st.st_mtime_ns, st.st_size, st.st_ino)
            self._mtime = st.st_mtime_ns
            self._version = "-".join(str(n) for n in seen)
            if seen == self._seen and not force:
                return
            self._seen = seen
            parsed = read(self.path)
        except InvalidFile as e:
            self._fail(str(e))
            return
        except Exception as e:  # anything else: keep going on the last good values
            self._seen = None  # and read again at the next check: the cause may be fixed
            self._fail(f"The settings file can't be read ({type(e).__name__}).")
            return
        self._explicit, self._extra = parsed.values, parsed.extra
        self._warnings = parsed.warnings
        self._error = None
        self._current = self._build()

    def _fail(self, message: str) -> None:
        if message != self._error:
            log.warning("vegapunk.toml: %s Keeping the last good values.", message)
        self._error = message

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._refresh()
            current = self._current
            return {
                "path": str(self.path),
                "mtime": self._mtime,
                "version": self._version,
                "error": self._error,
                "warnings": [*self._env_warnings, *self._warnings],
                "locked": [name for name in self._env],
                "options": [
                    {
                        "key": o.name,
                        "group": o.group,
                        "type": o.type,
                        "value": o.json_value(current[o.name]),
                        "default": o.json_value(o.default),
                        "min": _json_bound(o.min),
                        "max": _json_bound(o.max),
                        "unit": o.unit,
                        "hint": o.hint,
                        "env": o.env,
                        "logpose": o.logpose,
                        "locked": o.name in self._env,
                    }
                    for o in OPTIONS
                ],
            }

    # --- writing ---------------------------------------------------------------------------

    def save(self, changes: Mapping[str, object], expected_version: str | None) -> Options:
        """Apply the page's changes to the file and return the new options.

        `expected_version` is the `version` from `status()` the page loaded; None skips the check.
        """
        by_name = {o.name: o for o in OPTIONS}
        errors: dict[str, str] = {}
        clean: dict[str, Any] = {}
        for name, raw in changes.items():
            option = by_name.get(name)
            if option is None:
                errors[name] = "There is no such setting."
                continue
            try:
                value = option.coerce(raw)
            except ValueError as e:
                errors[name] = str(e)
                continue
            if name in self._env:
                if value != self._env[name]:
                    errors[name] = f"Set by {option.env} in the environment. Change it there."
                continue
            clean[name] = value
        if errors:
            raise InvalidOptions(errors)
        with self._lock:
            self._refresh()
            if self._error is not None:
                raise BrokenFile(
                    f"The settings file has an error, so it can't be saved: {self._error} "
                    "Fix the file, or replace it with the page's values."
                )
            if expected_version is not None and expected_version != self._version:
                raise StaleFile()
            together = check_together(self._current.as_dict() | clean)
            if together:
                raise InvalidOptions(together)
            explicit = dict(self._explicit)
            for name, value in clean.items():
                if value == by_name[name].default:
                    explicit.pop(name, None)
                else:
                    explicit[name] = value
            write(self.path, explicit, self._extra)
            self._refresh(force=True)
            return self._current

    def overwrite(self) -> Options:
        """Write the values in effect over the file, mending a file with an error.

        A file that was fixed by hand meanwhile is left alone.
        """
        with self._lock:
            self._refresh()
            if self._error is None:
                return self._current
            write(self.path, self._explicit, self._extra)
            self._refresh(force=True)
            return self._current


def _json_bound(value: Any) -> Any:
    if isinstance(value, timedelta):
        return int(value.total_seconds())
    return value
