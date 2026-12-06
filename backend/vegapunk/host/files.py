"""What the host's own /proc, /sys and filesystems say, read through read-only mounts.

`root` holds three mounts of the host: `proc` (its /proc), `sys` (its /sys) and `root` (its
/). Every method reads fixed paths under them and returns plain values. Nothing here takes
a path, a name or a pattern from a caller, so nothing a request or the agent says can
choose which file is read. Like `docker.py`, this module only reads, and a test pins its
public methods.

A file that is missing or does not parse means "not known": the method returns nothing for
it and never raises, so a host without sensors, or one of these mounts missing, still
gives the rest.
"""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

NAME_CAP = 120
MAX_ITEMS = 64  # per kind: cores, filesystems, disks, interfaces, sensors
SECTOR = 512  # /proc/diskstats counts 512-byte sectors, whatever the disk's own size

# Filesystems that hold data on a disk or a network share. Everything else (tmpfs, proc,
# overlay, squashfs, ...) is the kernel's or a container's own and is left out.
REAL_FILESYSTEMS = frozenset(
    {
        "ext2",
        "ext3",
        "ext4",
        "xfs",
        "btrfs",
        "zfs",
        "f2fs",
        "bcachefs",
        "jfs",
        "reiserfs",
        "vfat",
        "exfat",
        "ntfs",
        "ntfs3",
        "fuseblk",
        "nfs",
        "nfs4",
        "cifs",
        "smb3",
    }
)
# Block devices that are not disks: loop files, RAM disks, network block devices, optical.
_NOT_A_DISK = re.compile(r"^(loop|ram|zram|nbd|sr|fd)\d")
# Interfaces that are a container's or the kernel's own, not the host's links.
_NOT_A_LINK = re.compile(r"^(lo$|veth)")
_OCTAL = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True)
class Filesystem:
    mount: str  # as the host sees it, such as / or /mnt/tank
    device: str
    fstype: str
    used: int
    total: int


# Super-I/O chips (nct6775, it87, ...) report an input with nothing connected as a constant
# 127.5 °C or so. No sensor a homelab reads runs this hot, so a reading at or above it is
# taken for an unconnected input and left out.
UNCONNECTED_AT = 125.0


@dataclass(frozen=True)
class Sensor:
    """A temperature, and the sensor's own limits when it reports them, all in °C."""

    temp: float
    high: float | None = None
    crit: float | None = None


def _celsius(path: Path) -> float | None:
    """A reading in thousandths of a degree, if it is a believable temperature."""
    milli = _int(path)
    if milli is None or not -100_000 <= milli <= 250_000:
        return None
    return milli / 1000


def _limit(path: Path) -> float | None:
    """A limit in thousandths of a degree. Many chips report 0 or nonsense for a limit they
    don't have, so only one above 0 °C counts."""
    value = _celsius(path)
    return value if value is not None and value > 0 else None


def _trip_points(zone: Path) -> tuple[float | None, float | None]:
    """A thermal zone's limits: its lowest passive or hot trip point is its high limit, its
    lowest critical one its critical limit."""
    high: float | None = None
    crit: float | None = None
    for trip in _children(zone):
        match = re.match(r"^trip_point_(\d+)_type$", trip.name)
        if not match:
            continue
        at = _limit(zone / f"trip_point_{match.group(1)}_temp")
        kind = (_text(trip) or "").strip()
        if at is None:
            continue
        if kind in ("passive", "hot"):
            high = at if high is None else min(high, at)
        elif kind == "critical":
            crit = at if crit is None else min(crit, at)
    return high, crit


def _name(value: str) -> str:
    """A name the host gave (a mount point, a device, a sensor), kept printable and short."""
    return "".join(c for c in value if c.isprintable()).strip()[:NAME_CAP]


def _text(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def _int(path: Path) -> int | None:
    text = _text(path)
    try:
        return int(text.strip()) if text is not None else None
    except ValueError:
        return None


def _children(path: Path) -> list[Path]:
    try:
        return sorted(path.iterdir())[: MAX_ITEMS * 8]
    except OSError:
        return []


class HostFiles:
    def __init__(
        self,
        root: Path,
        *,
        mountinfo: Path = Path("/proc/self/mountinfo"),
        statvfs: Callable[[str], os.statvfs_result] = os.statvfs,
    ) -> None:
        self._proc = root / "proc"
        self._sys = root / "sys"
        self._root = root / "root"
        # This process's own mount table: the host's filesystems appear in it under the
        # mount of the host's /, which needs no access to another process.
        self._mountinfo = mountinfo
        self._statvfs = statvfs

    def available(self) -> bool:
        """Whether the host's /proc is mounted where it is expected."""
        return _text(self._proc / "loadavg") is not None

    def load(self) -> tuple[float, float, float] | None:
        """The 1, 5 and 15 minute load averages."""
        text = _text(self._proc / "loadavg")
        try:
            one, five, fifteen = (float(v) for v in (text or "").split()[:3])
        except ValueError:
            return None
        return one, five, fifteen

    def cpu_times(self) -> dict[str, tuple[int, int]]:
        """Per core, (busy, total) time in the kernel's ticks since boot."""
        out: dict[str, tuple[int, int]] = {}
        for line in (_text(self._proc / "stat") or "").splitlines():
            match = re.match(r"^cpu(\d+)\s+(.*)$", line)
            if not match:
                continue
            try:
                fields = [int(v) for v in match.group(2).split()[:8]]
            except ValueError:
                continue
            if len(fields) < 5:
                continue
            idle = fields[3] + fields[4]  # idle and waiting for I/O
            out[match.group(1)] = (sum(fields) - idle, sum(fields))
            if len(out) >= MAX_ITEMS:
                break
        return out

    def swap(self) -> tuple[int, int] | None:
        """(used, total) swap in bytes. None when it is not reported."""
        found: dict[str, int] = {}
        for line in (_text(self._proc / "meminfo") or "").splitlines():
            key, _, rest = line.partition(":")
            if key in ("SwapTotal", "SwapFree"):
                try:
                    found[key] = int(rest.split()[0]) * 1024
                except (ValueError, IndexError):
                    return None
        if len(found) != 2:
            return None
        return max(0, found["SwapTotal"] - found["SwapFree"]), found["SwapTotal"]

    def cpu_model(self) -> str | None:
        for line in (_text(self._proc / "cpuinfo") or "").splitlines():
            key, _, value = line.partition(":")
            if key.strip().lower() == "model name" and _name(value):
                return _name(value)
        return None

    def filesystems(self) -> list[Filesystem]:
        """The host's real filesystems, one per device (at its shortest mount point), with
        their size and use."""
        prefix = str(self._root)
        by_device: dict[str, tuple[str, str, str]] = {}  # device -> (mount, fstype, path)
        for line in (_text(self._mountinfo) or "").splitlines():
            head, sep, tail = line.partition(" - ")
            fields, after = head.split(), tail.split()
            if not sep or len(fields) < 5 or len(after) < 2:
                continue
            path = _OCTAL.sub(lambda m: chr(int(m.group(1), 8)), fields[4])
            fstype, device = after[0], _name(after[1])
            if fstype not in REAL_FILESYSTEMS or not device:
                continue
            if path != prefix and not path.startswith(prefix + "/"):
                continue
            mount = _name(path[len(prefix) :] or "/")
            if not mount:
                continue
            known = by_device.get(device)
            if known is None or len(mount) < len(known[0]):
                by_device[device] = (mount, fstype, path)
        out = []
        for device, (mount, fstype, path) in sorted(by_device.items(), key=lambda i: i[1][0]):
            try:
                stat = self._statvfs(path)
            except OSError:
                continue  # not reachable by this user: left out
            total = stat.f_blocks * stat.f_frsize
            if total <= 0:
                continue
            used = max(0, (stat.f_blocks - stat.f_bfree) * stat.f_frsize)
            out.append(Filesystem(mount, device, fstype, used, total))
            if len(out) >= MAX_ITEMS:
                break
        return out

    def disk_counters(self) -> dict[str, tuple[int, int]]:
        """Per whole disk, (bytes read, bytes written) since boot."""
        disks = {p.name for p in _children(self._sys / "block") if not _NOT_A_DISK.match(p.name)}
        out: dict[str, tuple[int, int]] = {}
        for line in (_text(self._proc / "diskstats") or "").splitlines():
            fields = line.split()
            if len(fields) < 10 or fields[2] not in disks:
                continue
            try:
                read, written = int(fields[5]) * SECTOR, int(fields[9]) * SECTOR
            except ValueError:
                continue
            name = _name(fields[2])
            if name:
                out[name] = (read, written)
            if len(out) >= MAX_ITEMS:
                break
        return out

    def net_counters(self) -> dict[str, tuple[int, int]]:
        """Per network interface, (bytes received, bytes sent) since boot. Interfaces that
        have never carried anything (unused tunnels and the like) are left out."""
        out: dict[str, tuple[int, int]] = {}
        for entry in _children(self._sys / "class" / "net"):
            if _NOT_A_LINK.match(entry.name):
                continue
            rx = _int(entry / "statistics" / "rx_bytes")
            tx = _int(entry / "statistics" / "tx_bytes")
            name = _name(entry.name)
            if rx is None or tx is None or not name or rx + tx == 0:
                continue
            out[name] = (rx, tx)
            if len(out) >= MAX_ITEMS:
                break
        return out

    def temperatures(self) -> dict[str, Sensor]:
        """Per sensor, degrees Celsius and its own high and critical limits when it has them.
        From the hardware monitors (`hwmon`), else from the kernel's thermal zones. A thermal
        zone is often also an hwmon chip named after the zone's type (a Raspberry Pi's
        `cpu_thermal`), which reports a critical limit at most: such a sensor takes its high
        and critical limits from the zone's trip points when it has none of its own, if
        exactly one zone has that type. Empty on a host or virtual machine with neither."""
        zones = self._zone_limits()
        return self._hwmon(zones) or self._thermal_zones()

    def _zone_limits(self) -> dict[str, tuple[float | None, float | None]]:
        """Per thermal zone type that only one zone has, its high and critical trip points."""
        by_type: dict[str, list[tuple[float | None, float | None]]] = {}
        for zone in self._zones():
            kind = _name(_text(zone / "type") or "")
            if kind:
                by_type.setdefault(kind, []).append(_trip_points(zone))
        return {kind: found[0] for kind, found in by_type.items() if len(found) == 1}

    def _zones(self) -> list[Path]:
        zones = [
            z
            for z in _children(self._sys / "class" / "thermal")
            if re.match(r"^thermal_zone\d+$", z.name)
        ]
        return sorted(zones, key=lambda z: int(z.name.removeprefix("thermal_zone")))

    def _hwmon(self, zones: dict[str, tuple[float | None, float | None]]) -> dict[str, Sensor]:
        out: dict[str, Sensor] = {}
        for chip in _children(self._sys / "class" / "hwmon"):
            chip_name = _name(_text(chip / "name") or "") or _name(chip.name)
            for reading in _children(chip):
                match = re.match(r"^temp(\d+)_input$", reading.name)
                if not match:
                    continue
                temp = _celsius(reading)
                if temp is None or temp >= UNCONNECTED_AT:
                    continue
                n = match.group(1)
                label = _name(_text(chip / f"temp{n}_label") or "")
                name = _name(f"{chip_name} {label or n}")
                high, crit = _limit(chip / f"temp{n}_max"), _limit(chip / f"temp{n}_crit")
                if high is None and chip_name in zones:
                    zone_high, zone_crit = zones[chip_name]
                    high, crit = zone_high, crit if crit is not None else zone_crit
                if name and name not in out:
                    out[name] = Sensor(temp, high, crit)
                if len(out) >= MAX_ITEMS:
                    return out
        return out

    def _thermal_zones(self) -> dict[str, Sensor]:
        out: dict[str, Sensor] = {}
        for zone in self._zones():
            temp = _celsius(zone / "temp")
            kind = _name(_text(zone / "type") or "") or _name(zone.name)
            if temp is None or temp >= UNCONNECTED_AT or not kind:
                continue
            high, crit = _trip_points(zone)
            name = (
                kind
                if kind not in out
                else _name(f"{kind} {zone.name.removeprefix('thermal_zone')}")
            )
            if name not in out:
                out[name] = Sensor(temp, high, crit)
            if len(out) >= MAX_ITEMS:
                break
        return out
