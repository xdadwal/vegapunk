"""Normalized records. Collectors produce them; ingest stores them; nothing downstream
needs to know which collector (or, later, which kind of source) they came from."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class HostFacts:
    hostname: str
    os: str
    kernel: str
    docker_version: str
    cpu_count: int
    mem_total: int


@dataclass(frozen=True)
class HostSample:
    cpu_pct: float | None
    mem_used: int
    mem_total: int
    disk_used: int
    disk_total: int
    boot_time: datetime


@dataclass(frozen=True)
class ContainerObservation:
    id: str
    name: str  # Docker's leading "/" removed
    image: str
    state: str
    health: str | None
    restart_count: int
    started_at: datetime | None
    oom_killed: bool = False
    exit_marker: str | None = None  # Docker's FinishedAt; None if it never exited
    exit_code: int | None = None  # Docker's State.ExitCode; None if it never exited


@dataclass(frozen=True)
class ContainerList:
    """A complete listing: a stored container missing from it is marked removed."""

    items: tuple[ContainerObservation, ...]


@dataclass(frozen=True)
class ContainerSample:
    container_id: str
    cpu_pct: float | None
    mem_used: int | None
    mem_limit: int | None
    # Bytes a second over the last capture interval: network received and sent (all of its
    # interfaces), and read from and written to disk. None on the first cycle, after a counter
    # went backwards, and for a container Docker gives no counters for (host networking has no
    # network counters of its own).
    net_rx: float | None = None
    net_tx: float | None = None
    disk_read: float | None = None
    disk_write: float | None = None


# The readings a host can give beyond its three totals. Rates are per second; an instance
# names the core, mount point, disk, interface or sensor, and is "" for the whole host.
METRICS = (
    "load1",
    "load5",
    "load15",
    "cpu_core",  # percent, per core
    "swap_used",  # bytes
    "swap_total",
    "fs_used",  # bytes, per mount point
    "fs_total",
    "fs_pct",
    "disk_read",  # bytes per second, per disk
    "disk_write",
    "net_rx",  # bytes per second, per interface
    "net_tx",
    "temp",  # degrees Celsius, per sensor
    "temp_high",  # the sensor's own high limit, when it reports one
    "temp_crit",  # and its critical limit
)


@dataclass(frozen=True)
class Reading:
    metric: str  # one of METRICS
    instance: str
    value: float


@dataclass(frozen=True)
class HostReadings:
    values: tuple[Reading, ...]


@dataclass(frozen=True)
class FilesystemInfo:
    mount: str
    device: str
    fstype: str


@dataclass(frozen=True)
class HostInventory:
    """What the host is made of. A complete listing: a stored filesystem missing from it
    is forgotten."""

    cpu_model: str | None
    filesystems: tuple[FilesystemInfo, ...]


Record = HostFacts | HostSample | ContainerList | ContainerSample | HostReadings | HostInventory
