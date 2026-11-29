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
# An IANA time zone name: Region/City, Region/Area/City, or a single word such as UTC.
ZONE = re.compile(r"^(?=.{1,64}$)[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$")
_OCTAL = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True)
class Filesystem:
    mount: str  # as the host sees it, such as / or /mnt/tank
    device: str
    fstype: str
    used: int
    total: int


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

    def timezone(self) -> str | None:
        """The host's time zone as an IANA name such as Europe/Berlin, from /etc/timezone or
        where /etc/localtime points. None when neither says."""
        named = (_text(self._root / "etc" / "timezone") or "").strip()
        if not named:
            try:
                target = os.readlink(self._root / "etc" / "localtime")
            except OSError:
                return None
            _, found, named = target.partition("zoneinfo/")
            if not found:
                return None
        return named if ZONE.match(named) else None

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

    def temperatures(self) -> dict[str, float]:
        """Per sensor, degrees Celsius. Empty on a host (or a virtual machine) without any."""
        out: dict[str, float] = {}
        for chip in _children(self._sys / "class" / "hwmon"):
            chip_name = _name(_text(chip / "name") or "") or _name(chip.name)
            for reading in _children(chip):
                match = re.match(r"^temp(\d+)_input$", reading.name)
                if not match:
                    continue
                milli = _int(reading)
                if milli is None or not -100_000 <= milli <= 250_000:
                    continue
                label = _name(_text(chip / f"temp{match.group(1)}_label") or "")
                name = _name(f"{chip_name} {label or match.group(1)}")
                if name and name not in out:
                    out[name] = milli / 1000
                if len(out) >= MAX_ITEMS:
                    return out
        return out
