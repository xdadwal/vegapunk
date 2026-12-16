import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    static_dir: Path | None
    secure_cookies: bool
    capture: bool = False
    # Ask the AI provider for a conversation's title. Off unless built by `load_settings`, so
    # tests that script a model's turns get no extra request unless they ask.
    agent_titles: bool = False
    # Creating the admin account needs the token printed at startup. Off unless built by
    # `load_settings`, so tests can create the account without reading the output.
    setup_token: bool = False
    # Only checks VEGAPUNK_CAPTURE_INTERVAL at startup: the interval in use is
    # `capture.interval` from the settings file, where that variable, when set, wins.
    capture_interval: int = 30
    docker_url: str = "unix:///var/run/docker.sock"
    disk_path: Path = Path("/")
    # Where the host's /proc, /sys and / are mounted read-only (as proc, sys and root under
    # it). None when they are not: only what the container itself can see is captured.
    host_root: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vegapunk.db"

    @property
    def conversations_path(self) -> Path:
        """The agent's conversations, kept by logpose in its own database file."""
        return self.data_dir / "conversations.db"

    @property
    def traces_path(self) -> Path:
        """Where checks, investigations, proposals and fixes keep their traces while trace
        export is on (chat's stay in `conversations.db`). Written by logpose."""
        return self.data_dir / "traces.db"


def _interval(env: Mapping[str, str]) -> int:
    raw = env.get("VEGAPUNK_CAPTURE_INTERVAL", "15").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise ValueError(
            f"VEGAPUNK_CAPTURE_INTERVAL must be a whole number of seconds, 1 or more (got {raw!r})"
        )
    return value


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    static = env.get("VEGAPUNK_STATIC_DIR", "").strip()
    host_root = env.get("VEGAPUNK_HOST_ROOT", "").strip()
    return Settings(
        data_dir=Path(env.get("VEGAPUNK_DATA_DIR", "data")),
        static_dir=Path(static) if static else None,
        secure_cookies=env.get("VEGAPUNK_SECURE_COOKIES") == "1",
        capture=True,
        agent_titles=True,
        setup_token=True,
        capture_interval=_interval(env),
        docker_url=env.get("VEGAPUNK_DOCKER_URL", "unix:///var/run/docker.sock"),
        disk_path=Path(env.get("VEGAPUNK_DISK_PATH", "/")),
        host_root=Path(host_root) if host_root else None,
    )
