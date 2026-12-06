"""A small copy of what a Linux host's /proc, /sys and / look like through the mounts."""

import os
from pathlib import Path

from vegapunk.host.files import HostFiles

GIB = 1024**3


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def stat_line(core: str, busy: int, idle: int) -> str:
    # user nice system idle iowait irq softirq steal
    return f"cpu{core} {busy} 0 0 {idle} 0 0 0 0 0 0\n"


def make_host(root: Path, *, cores=((100, 900), (500, 500))) -> Path:
    proc, sys = root / "proc", root / "sys"
    write(proc / "loadavg", "0.47 0.40 0.29 5/304 7\n")
    write(
        proc / "stat",
        "cpu  600 0 0 1400 0 0 0 0 0 0\n"
        + "".join(stat_line(str(i), b, idle) for i, (b, idle) in enumerate(cores))
        + "intr 1 2 3\nctxt 5\n",
    )
    write(
        proc / "meminfo",
        "MemTotal:       16000000 kB\nSwapCached:            0 kB\n"
        "SwapTotal:       1048576 kB\nSwapFree:         786432 kB\n",
    )
    write(
        proc / "cpuinfo",
        "processor\t: 0\nmodel name\t: Intel(R) N100\n"
        "processor\t: 1\nmodel name\t: Intel(R) N100\n",
    )
    write(
        proc / "diskstats",
        "   7       0 loop0 5 0 80 0 0 0 0 0 0 0 0\n"
        " 254       0 vda 100 0 2000 0 50 0 1000 0 0 0 0\n"
        " 254       1 vda1 90 0 1800 0 40 0 900 0 0 0 0\n"
        " 254      16 vdb 10 0 200 0 5 0 100 0 0 0 0\n"
        "garbage line\n",
    )
    for disk in ("loop0", "ram0", "nbd0", "vda", "vdb"):
        (sys / "block" / disk).mkdir(parents=True)
    for name, rx, tx in (
        ("eth0", 8_000, 4_000),
        ("lo", 50, 50),
        ("veth12ab", 9, 9),
        ("tunl0", 0, 0),
    ):
        write(sys / "class" / "net" / name / "statistics" / "rx_bytes", f"{rx}\n")
        write(sys / "class" / "net" / name / "statistics" / "tx_bytes", f"{tx}\n")
    write(sys / "class" / "net" / "bonding_masters", "\n")  # a file, not an interface
    hwmon = sys / "class" / "hwmon" / "hwmon0"
    write(hwmon / "name", "coretemp\n")
    write(hwmon / "temp1_input", "45000\n")
    write(hwmon / "temp1_label", "Package id 0\n")
    write(hwmon / "temp1_max", "80000\n")
    write(hwmon / "temp1_crit", "100000\n")
    write(hwmon / "temp2_crit", "0\n")  # a limit of 0 is a chip with none
    write(hwmon / "temp2_input", "41500\n")
    write(hwmon / "temp3_input", "not a number\n")
    write(hwmon / "temp4_input", "999999000\n")
    (root / "root").mkdir()
    return root


def mountinfo_line(mount: str, fstype: str, device: str) -> str:
    return f"36 35 98:0 / {mount} rw,noatime master:1 - {fstype} {device} rw\n"


def make_mounts(root: Path, mounts) -> Path:
    """`mounts` is (host mount point, fstype, device). Returns the mountinfo file."""
    base = str(root / "root")
    lines = [mountinfo_line("/", "overlay", "overlay"), mountinfo_line("/proc", "proc", "proc")]
    for mount, fstype, device in mounts:
        lines.append(mountinfo_line(base + ("" if mount == "/" else mount), fstype, device))
    path = root / "mountinfo"
    path.write_text("".join(lines))
    return path


def fake_statvfs(sizes: dict[str, tuple[int, int]], root: Path):
    """`sizes` maps a host mount point to (used, total) bytes. Others raise, as a path this
    user may not enter would."""
    base = str(root / "root")

    def statvfs(path: str):
        mount = path[len(base) :] or "/"
        if mount not in sizes:
            raise PermissionError(13, "Permission denied", path)
        used, total = sizes[mount]
        blocks = total // 4096
        free = (total - used) // 4096
        return os.statvfs_result((4096, 4096, blocks, free, free, 0, 0, 0, 0, 255))

    return statvfs


DEFAULT_MOUNTS = (
    ("/", "ext4", "/dev/vda1"),
    ("/var/lib/docker", "ext4", "/dev/vda1"),  # the same device again: one row, at "/"
    ("/mnt/tank", "zfs", "tank"),
    ("/run", "tmpfs", "tmpfs"),
    ("/boot/efi", "vfat", "/dev/vda2"),
)
DEFAULT_SIZES = {
    "/": (40 * GIB, 100 * GIB),
    "/var/lib/docker": (40 * GIB, 100 * GIB),
    "/mnt/tank": (950 * GIB, 1000 * GIB),
    # /boot/efi is not listed: this user may not read it
}


def host_files(root: Path, mounts=DEFAULT_MOUNTS, sizes=DEFAULT_SIZES, **over) -> HostFiles:
    make_host(root, **over)
    return HostFiles(root, mountinfo=make_mounts(root, mounts), statvfs=fake_statvfs(sizes, root))
