"""Vegapunk's settings file: every tunable limit, kept in `<data dir>/vegapunk.toml`."""

from vegapunk.options.schema import OPTIONS, Options
from vegapunk.options.store import BrokenFile, InvalidOptions, OptionStore, StaleFile


def current(store: OptionStore | None) -> Options:
    """The options in effect now: the store's, or the defaults when there is no store (a part
    built on its own, as in tests). Read once at the start of a run, never kept across runs."""
    return store.current() if store is not None else Options.defaults()


def app_options(app) -> Options:
    """The options in effect now for a request: the app's store (made at startup) or the
    defaults before it exists."""
    return current(getattr(app.state, "options", None))


def capture_interval(options: Options) -> int:
    """The capture interval in whole seconds: how often the host is read, and what every
    "is this fresh?" and "how many samples to expect" is measured against."""
    return int(options.capture.interval.total_seconds())


__all__ = [
    "OPTIONS",
    "BrokenFile",
    "InvalidOptions",
    "OptionStore",
    "Options",
    "StaleFile",
    "app_options",
    "capture_interval",
    "current",
]
