"""Collectors turn what they read from the host into normalized records.

Everything downstream (ingest, storage, API, UI) sees only the records, so a new source
of data is a new collector and nothing else changes.
"""

from datetime import datetime
from typing import Protocol

from vegapunk.capture.records import (
    ContainerList,
    ContainerObservation,
    ContainerSample,
    FilesystemInfo,
    HostFacts,
    HostInventory,
    HostReadings,
    HostSample,
    Reading,
    Record,
)
from vegapunk.config import Settings
from vegapunk.host.actions import is_helper
from vegapunk.host.docker import DockerError, DockerHost
from vegapunk.host.files import HostFiles
from vegapunk.host.system import SystemHost

SOURCES = ("host", "docker")
# The deeper host readings. Not in SOURCES, which the screens treat as required: this one
# exists only where the host is mounted, and the Host screen reports it on its own.
DETAIL_SOURCE = "host_detail"


class Collector(Protocol):
    name: str

    def collect(self, now: datetime) -> list[Record]:
        """Read the source. Raises when it cannot be read."""
        ...


def cpu_percent(previous: tuple[int, int] | None, current: tuple[int, int] | None) -> float | None:
    """A container's share of the whole host's CPU, 0 to 100.

    Each tuple is (container CPU time, host CPU time) in nanoseconds. None when it cannot
    be known: no earlier reading, no time elapsed, or a counter that went backwards (the
    container restarted).
    """
    if previous is None or current is None:
        return None
    container = current[0] - previous[0]
    system = current[1] - previous[1]
    if system <= 0 or container < 0:
        return None
    return min(100.0, container / system * 100)


def memory_used(memory_stats: dict) -> int | None:
    """Memory in use, without reclaimable page cache: Docker's own convention."""
    usage = memory_stats.get("usage")
    if usage is None:
        return None
    detail = memory_stats.get("stats") or {}
    for key in ("total_inactive_file", "inactive_file", "cache"):
        if key in detail:
            return max(0, usage - detail[key])
    return usage


def memory_limit(limit: int | None, host_mem_total: int) -> int | None:
    """Docker reports the host's total as the limit when none is set."""
    if limit is None or limit >= host_mem_total:
        return None
    return limit


def _started_at(raw: str | None) -> datetime | None:
    if not raw or raw.startswith("0001-"):
        return None
    return datetime.fromisoformat(raw)


def _exit_marker(raw: str | None) -> str | None:
    if not raw or raw.startswith("0001-"):
        return None
    return raw


def _exit_code(state: dict) -> int | None:
    code = state.get("ExitCode")
    if _exit_marker(state.get("FinishedAt")) is None or isinstance(code, bool):
        return None
    return code if isinstance(code, int) else None


class HostCollector:
    name = "host"

    def __init__(self, system: SystemHost) -> None:
        self._system = system

    def collect(self, now: datetime) -> list[Record]:
        mem_used, mem_total = self._system.memory()
        disk_used, disk_total = self._system.disk()
        return [
            HostSample(
                cpu_pct=self._system.cpu_percent(),
                mem_used=mem_used,
                mem_total=mem_total,
                disk_used=disk_used,
                disk_total=disk_total,
                boot_time=self._system.boot_time(),
            )
        ]


class DockerCollector:
    name = "docker"

    def __init__(self, docker: DockerHost) -> None:
        self._docker = docker
        # Each running container's previous (container, host) CPU counters.
        self._cpu: dict[str, tuple[int, int]] = {}
        # Each running container's previous network and disk byte counters, and when.
        self._io: dict[str, tuple[datetime, IoCounters]] = {}

    def collect(self, now: datetime) -> list[Record]:
        info = self._docker.info()
        facts = HostFacts(
            hostname=info.get("Name", ""),
            os=info.get("OperatingSystem", ""),
            kernel=info.get("KernelVersion", ""),
            docker_version=self._docker.version(),
            cpu_count=info.get("NCPU", 0),
            mem_total=info.get("MemTotal", 0),
        )
        listed = self._docker.list_containers()

        observations = []
        samples = []
        seen: set[str] = set()
        for a in listed:
            # A host-command helper is short-lived and never a service: no row, no sample.
            if is_helper(a["Name"].lstrip("/")):
                continue
            state = a["State"]
            observations.append(
                ContainerObservation(
                    id=a["Id"],
                    name=a["Name"].lstrip("/"),
                    image=a["Config"]["Image"],
                    state=state["Status"],
                    health=(state.get("Health") or {}).get("Status"),
                    restart_count=a.get("RestartCount", 0),
                    started_at=_started_at(state.get("StartedAt")),
                    oom_killed=bool(state.get("OOMKilled", False)),
                    exit_marker=_exit_marker(state.get("FinishedAt")),
                    exit_code=_exit_code(state),
                )
            )
            if state["Status"] == "running":
                sample = self._sample(a["Id"], facts.mem_total, seen, now)
                if sample is not None:
                    samples.append(sample)

        # Forget the counters of containers that are gone or no longer running.
        self._cpu = {cid: v for cid, v in self._cpu.items() if cid in seen}
        self._io = {cid: v for cid, v in self._io.items() if cid in seen}
        return [facts, ContainerList(tuple(observations)), *samples]

    def _sample(
        self, cid: str, host_mem_total: int, seen: set[str], now: datetime
    ) -> ContainerSample | None:
        try:
            stats = self._docker.container_stats(cid)
        except DockerError:
            return None  # one container failing must not fail the cycle
        if stats is None:
            return None  # deleted between the listing and now
        cpu = stats.get("cpu_stats") or {}
        total = (cpu.get("cpu_usage") or {}).get("total_usage")
        system = cpu.get("system_cpu_usage")
        counters = (total, system) if total is not None and system is not None else None
        pct = cpu_percent(self._cpu.get(cid), counters)
        if counters is not None:
            self._cpu[cid] = counters
            seen.add(cid)
        memory = stats.get("memory_stats") or {}
        io = io_counters(stats)
        rates: list[float | None] = [None] * 4
        before = self._io.get(cid)
        if before is not None:
            elapsed = (now - before[0]).total_seconds()
            rates = [_rate(b, a, elapsed) for b, a in zip(before[1], io, strict=True)]
        self._io[cid] = (now, io)
        seen.add(cid)
        return ContainerSample(
            container_id=cid,
            cpu_pct=pct,
            mem_used=memory_used(memory),
            mem_limit=memory_limit(memory.get("limit"), host_mem_total),
            net_rx=rates[0],
            net_tx=rates[1],
            disk_read=rates[2],
            disk_write=rates[3],
        )


IoCounters = tuple[int | None, int | None, int | None, int | None]


def io_counters(stats: dict) -> IoCounters:
    """A container's byte counters from Docker's stats: network received and sent (summed over
    its interfaces) and disk read and written. None for what Docker doesn't report: no
    `networks` with host networking, no `blkio_stats` at all."""
    networks = stats.get("networks")
    rx = tx = None
    if isinstance(networks, dict) and networks:
        rx = sum(int((n or {}).get("rx_bytes") or 0) for n in networks.values())
        tx = sum(int((n or {}).get("tx_bytes") or 0) for n in networks.values())
    blkio = stats.get("blkio_stats")
    read = write = None
    if isinstance(blkio, dict):
        # A null or empty list is a container that hasn't touched a disk yet (cgroup v2 lists a
        # device only once it is used); `docker stats` shows it as 0B / 0B, and so does this.
        entries = blkio.get("io_service_bytes_recursive") or []
        # cgroup v2 says "read"/"write", v1 "Read"/"Write" (and a "Total" left out here).
        ops = [(str(e.get("op", "")).lower(), int(e.get("value") or 0)) for e in entries]
        read = sum(v for op, v in ops if op == "read")
        write = sum(v for op, v in ops if op == "write")
    return rx, tx, read, write


def _rate(before: int | None, after: int | None, elapsed: float) -> float | None:
    """Bytes a second between two counter readings; None if either is missing, no time
    passed, or the counter went backwards (the container's network or device was reset)."""
    if before is None or after is None or elapsed <= 0 or after < before:
        return None
    return round((after - before) / elapsed, 2)


class HostDetailCollector:
    """Everything `HostFiles` can read: load, each core, swap, filesystems, disks, network
    and temperatures. Its own source, so a failure here never stops the host's totals.

    Counters since boot (CPU time, bytes moved) become rates by comparing with the previous
    reading, kept in memory: the first cycle gives none of those, and neither does a counter
    that went backwards (a device that was replaced, or a reboot).
    """

    name = DETAIL_SOURCE

    def __init__(self, files: HostFiles) -> None:
        self._files = files
        self._at: datetime | None = None
        self._cpu: dict[str, tuple[int, int]] = {}
        self._disk: dict[str, tuple[int, int]] = {}
        self._net: dict[str, tuple[int, int]] = {}

    def collect(self, now: datetime) -> list[Record]:
        files = self._files
        if not files.available():
            raise RuntimeError(
                "The host's /proc is not mounted. See the install guide for the host mounts."
            )
        out: list[Reading] = []
        load = files.load()
        if load is not None:
            out += [Reading(f"load{n}", "", v) for n, v in zip((1, 5, 15), load, strict=True)]
        swap = files.swap()
        if swap is not None:
            out += [Reading("swap_used", "", swap[0]), Reading("swap_total", "", swap[1])]
        filesystems = files.filesystems()
        for fs in filesystems:
            out += [
                Reading("fs_used", fs.mount, fs.used),
                Reading("fs_total", fs.mount, fs.total),
                Reading("fs_pct", fs.mount, round(fs.used / fs.total * 100, 2)),
            ]
        for name, sensor in files.temperatures().items():
            out.append(Reading("temp", name, sensor.temp))
            if sensor.high is not None:
                out.append(Reading("temp_high", name, sensor.high))
            if sensor.crit is not None:
                out.append(Reading("temp_crit", name, sensor.crit))

        elapsed = (now - self._at).total_seconds() if self._at is not None else 0.0
        cpu, disk, net = files.cpu_times(), files.disk_counters(), files.net_counters()
        for core, (busy, total) in cpu.items():
            before = self._cpu.get(core)
            if before is not None and total > before[1] and busy >= before[0]:
                share = (busy - before[0]) / (total - before[1]) * 100
                out.append(Reading("cpu_core", core, round(min(100.0, share), 2)))
        if elapsed > 0:
            for name, pair, known, metrics in (
                *((n, p, self._disk, ("disk_read", "disk_write")) for n, p in disk.items()),
                *((n, p, self._net, ("net_rx", "net_tx")) for n, p in net.items()),
            ):
                before = known.get(name)
                if before is None or pair[0] < before[0] or pair[1] < before[1]:
                    continue
                for metric, new, old in zip(metrics, pair, before, strict=True):
                    out.append(Reading(metric, name, round((new - old) / elapsed, 1)))
        self._at, self._cpu, self._disk, self._net = now, cpu, disk, net

        inventory = HostInventory(
            cpu_model=files.cpu_model(),
            filesystems=tuple(FilesystemInfo(f.mount, f.device, f.fstype) for f in filesystems),
        )
        return [inventory, HostReadings(tuple(out))]


def build_collectors(settings: Settings) -> list[Collector]:
    collectors: list[Collector] = [
        HostCollector(SystemHost(settings.disk_path)),
        DockerCollector(DockerHost(settings.docker_url)),
    ]
    if settings.host_root is not None:
        collectors.append(HostDetailCollector(HostFiles(settings.host_root)))
    return collectors
