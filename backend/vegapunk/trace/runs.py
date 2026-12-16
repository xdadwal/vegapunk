"""What a traced run needs: where its spans go, and the labels that link its trace to the
Vegapunk run (`agent_runs`) it belongs to.

Chat keeps its spans in `conversations.db`, beside its sessions. Checks, investigations,
proposals and fixes keep no session and use a throwaway database deleted after the run; while
trace export is on they use `traces.db` instead, so the sender finds their spans.
"""

import secrets
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from logpose import Tracing

from vegapunk.config import Settings


@contextmanager
def run_database(tracing: Tracing | None, settings: Settings | None, prefix: str) -> Iterator[Path]:
    """The database a check-shaped run gives logpose: `traces.db` while it is traced, else a
    file in a temporary directory removed when the block ends (as before tracing)."""
    if tracing is not None and settings is not None:
        settings.traces_path.parent.mkdir(parents=True, exist_ok=True)
        yield settings.traces_path
        return
    with tempfile.TemporaryDirectory(prefix=prefix) as scratch:
        yield Path(scratch) / "logpose.db"


def run_labels(tracing: Tracing | None, run_id: int | None, kind: str, phase: int = 1) -> dict:
    """Keyword arguments for logpose's `stream` that name the Vegapunk run in its trace, or
    none when the run isn't traced.

    logpose's run id is `vegapunk-run-<id>-<phase>-<random>`: a run that asks the model more
    than once (a check's two phases, a fix's outcome question) is one logpose run per request,
    and the random part keeps an id that was recorded before (a database restored from a
    backup reuses ids) from ever failing a run. The same id and kind also go on every span as
    `logpose.metadata.vegapunk.run_id` and `logpose.metadata.vegapunk.kind`, which platforms
    show as metadata and can filter on."""
    if tracing is None:
        return {}
    metadata: dict[str, str] = {"vegapunk.kind": kind}
    if run_id is None:  # the run couldn't be recorded: no id to give
        return {"metadata": metadata}
    metadata["vegapunk.run_id"] = str(run_id)
    return {
        "run_id": f"vegapunk-run-{run_id}-{phase}-{secrets.token_hex(3)}",
        "metadata": metadata,
    }
