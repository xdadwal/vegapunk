"""Vegapunk's settings file: every tunable limit, kept in `<data dir>/vegapunk.toml`."""

from vegapunk.options.schema import OPTIONS, Options
from vegapunk.options.store import BrokenFile, InvalidOptions, OptionStore, StaleFile


def current(store: OptionStore | None) -> Options:
    """The options in effect now: the store's, or the defaults when there is no store (a part
    built on its own, as in tests). Read once at the start of a run, never kept across runs."""
    return store.current() if store is not None else Options.defaults()


__all__ = [
    "OPTIONS",
    "BrokenFile",
    "InvalidOptions",
    "OptionStore",
    "Options",
    "StaleFile",
    "current",
]
