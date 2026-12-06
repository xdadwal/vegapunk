from pathlib import Path

import pytest

from tests.hostroot import GIB, fake_statvfs, host_files, make_host, make_mounts, write
from vegapunk.host.files import Filesystem, HostFiles, Sensor


def test_public_surface_is_exactly_the_read_methods():
    public = {n for n in vars(HostFiles) if not n.startswith("_")}
    assert public == {
        "available",
        "load",
        "cpu_times",
        "swap",
        "cpu_model",
        "filesystems",
        "disk_counters",
        "net_counters",
        "temperatures",
    }


def test_no_method_takes_anything_from_a_caller():
    import inspect

    for name in (n for n in vars(HostFiles) if not n.startswith("_")):
        assert list(inspect.signature(getattr(HostFiles, name)).parameters) == ["self"], name


def test_reads_a_host(tmp_path):
    files = host_files(tmp_path)
    assert files.available() is True
    assert files.load() == (0.47, 0.40, 0.29)
    assert files.cpu_times() == {"0": (100, 1000), "1": (500, 1000)}
    assert files.swap() == (262144 * 1024, 1048576 * 1024)
    assert files.cpu_model() == "Intel(R) N100"
    assert files.disk_counters() == {"vda": (2000 * 512, 1000 * 512), "vdb": (200 * 512, 100 * 512)}
    assert files.net_counters() == {"eth0": (8_000, 4_000)}
    assert files.temperatures() == {
        "coretemp Package id 0": Sensor(45.0, 80.0, 100.0),
        "coretemp 2": Sensor(41.5, None, None),
    }


def test_thermal_zones_are_read_when_there_is_no_hwmon(tmp_path):
    make_host(tmp_path)
    sys = tmp_path / "sys"
    for path in (sys / "class" / "hwmon").rglob("*"):
        if path.is_file():
            path.unlink()
    zone = sys / "class" / "thermal" / "thermal_zone0"
    write(zone / "type", "cpu-thermal\n")
    write(zone / "temp", "61234\n")
    write(zone / "trip_point_0_type", "passive\n")
    write(zone / "trip_point_0_temp", "80000\n")
    write(zone / "trip_point_1_type", "critical\n")
    write(zone / "trip_point_1_temp", "90000\n")
    other = sys / "class" / "thermal" / "thermal_zone1"
    write(other / "type", "cpu-thermal\n")  # the same type twice gets its number
    write(other / "temp", "40000\n")
    write(sys / "class" / "thermal" / "cooling_device0" / "type", "fan\n")  # not a zone
    files = HostFiles(tmp_path, mountinfo=tmp_path / "none")
    assert files.temperatures() == {
        "cpu-thermal": Sensor(61.234, 80.0, 90.0),
        "cpu-thermal 1": Sensor(40.0, None, None),
    }


def test_thermal_zones_are_not_read_beside_hwmon(tmp_path):
    make_host(tmp_path)
    zone = tmp_path / "sys" / "class" / "thermal" / "thermal_zone0"
    write(zone / "type", "acpitz\n")
    write(zone / "temp", "50000\n")
    assert "acpitz" not in HostFiles(tmp_path, mountinfo=tmp_path / "none").temperatures()


def test_an_unconnected_input_is_not_a_sensor(tmp_path):
    """Super-I/O chips report an input with nothing on it as a constant 127.5 °C (or more),
    above its alarm limit: it must not read as a hot sensor."""
    make_host(tmp_path)
    chip = tmp_path / "sys" / "class" / "hwmon" / "hwmon1"
    write(chip / "name", "nct6775\n")
    write(chip / "temp1_input", "127500\n")
    write(chip / "temp1_label", "AUXTIN\n")
    write(chip / "temp1_max", "80000\n")
    write(chip / "temp2_input", "124000\n")  # hot, but a real reading
    temps = HostFiles(tmp_path, mountinfo=tmp_path / "none").temperatures()
    assert "nct6775 AUXTIN" not in temps
    assert temps["nct6775 2"] == Sensor(124.0, None, None)


def test_a_zone_listed_as_hwmon_gets_its_trip_points(tmp_path):
    """On a Raspberry Pi the CPU's thermal zone is also an hwmon chip named after the zone,
    with a critical limit at most: its passive trip point is its high limit."""
    make_host(tmp_path)
    sys = tmp_path / "sys"
    chip = sys / "class" / "hwmon" / "hwmon1"
    write(chip / "name", "cpu_thermal\n")
    write(chip / "temp1_input", "61000\n")
    write(chip / "temp1_crit", "110000\n")
    zone = sys / "class" / "thermal" / "thermal_zone0"
    write(zone / "type", "cpu_thermal\n")
    write(zone / "temp", "61000\n")
    write(zone / "trip_point_0_type", "passive\n")
    write(zone / "trip_point_0_temp", "80000\n")
    write(zone / "trip_point_1_type", "critical\n")
    write(zone / "trip_point_1_temp", "110000\n")
    temps = HostFiles(tmp_path, mountinfo=tmp_path / "none").temperatures()
    assert temps["cpu_thermal 1"] == Sensor(61.0, 80.0, 110.0)
    assert "cpu_thermal" not in temps  # the zone is not listed twice
    assert temps["coretemp Package id 0"] == Sensor(45.0, 80.0, 100.0)  # its own limits stay


def test_zones_of_the_same_type_lend_no_limits(tmp_path):
    """Two zones of one type can't say which is the chip's: neither lends its trip points."""
    make_host(tmp_path)
    sys = tmp_path / "sys"
    chip = sys / "class" / "hwmon" / "hwmon1"
    write(chip / "name", "acpitz\n")
    write(chip / "temp1_input", "50000\n")
    for n, at in ((0, "70000"), (1, "90000")):
        zone = sys / "class" / "thermal" / f"thermal_zone{n}"
        write(zone / "type", "acpitz\n")
        write(zone / "temp", "50000\n")
        write(zone / "trip_point_0_type", "passive\n")
        write(zone / "trip_point_0_temp", f"{at}\n")
    temps = HostFiles(tmp_path, mountinfo=tmp_path / "none").temperatures()
    assert temps["acpitz 1"] == Sensor(50.0, None, None)


def test_filesystems_are_real_ones_once_per_device_at_the_shortest_mount(tmp_path):
    assert host_files(tmp_path).filesystems() == [
        Filesystem("/", "/dev/vda1", "ext4", 40 * GIB, 100 * GIB),
        Filesystem("/mnt/tank", "tank", "zfs", 950 * GIB, 1000 * GIB),
    ]


def test_a_mount_outside_the_host_root_is_never_measured(tmp_path):
    make_host(tmp_path)
    info = tmp_path / "mountinfo"
    base = str(tmp_path / "root")
    info.write_text(
        "36 35 98:0 / /data rw - ext4 /dev/sdz rw\n"  # this container's own volume
        f"36 35 98:0 / {base}-other rw - ext4 /dev/sdy rw\n"  # a prefix, not a child
        f"36 35 98:0 / {base}/srv rw - ext4 /dev/sdx rw\n"
    )
    asked = []

    def statvfs(path):
        asked.append(path)
        return fake_statvfs({"/srv": (1, 4096 * 10)}, tmp_path)(path)

    files = HostFiles(tmp_path, mountinfo=info, statvfs=statvfs)
    assert [f.mount for f in files.filesystems()] == ["/srv"]
    assert asked == [f"{base}/srv"]


def test_mount_points_are_unescaped_and_hostile_names_are_made_plain(tmp_path):
    make_host(tmp_path)
    base = str(tmp_path / "root")
    info = tmp_path / "mountinfo"
    info.write_text(
        f"36 35 98:0 / {base}/mnt/my\\040disk rw - ext4 /dev/sda1 rw\n"
        f"36 35 98:0 / {base}/mnt/x\\012y rw - ext4 /dev/sdb1\x1b[31m rw\n"
        f"36 35 98:0 / {base}/mnt/{'z' * 400} rw - ext4 /dev/sdc1 rw\n"
        "not a mountinfo line\n"
        f"36 35 98:0 / {base}/mnt/short - ext4\n"
    )
    files = HostFiles(tmp_path, mountinfo=info, statvfs=lambda p: fake_statvfs({}, tmp_path)("x"))
    assert files.filesystems() == []  # none can be measured, and nothing raised

    sizes = {"/mnt/my disk": (1, 40960), "/mnt/x\ny": (1, 40960), "/mnt/" + "z" * 400: (1, 40960)}
    files = HostFiles(tmp_path, mountinfo=info, statvfs=fake_statvfs(sizes, tmp_path))
    found = {f.mount: f.device for f in files.filesystems()}
    assert found["/mnt/my disk"] == "/dev/sda1"
    assert found["/mnt/xy"] == "/dev/sdb1[31m"  # control characters removed
    assert max(len(m) for m in found) == 120


def test_an_empty_filesystem_size_is_left_out(tmp_path):
    files = host_files(tmp_path, sizes={"/": (0, 0), "/mnt/tank": (5, 4096 * 100)})
    assert [f.mount for f in files.filesystems()] == ["/mnt/tank"]


def test_nothing_mounted_gives_nothing_and_never_raises(tmp_path):
    files = HostFiles(tmp_path / "absent", mountinfo=tmp_path / "none")
    assert files.available() is False
    assert files.load() is None and files.swap() is None and files.cpu_model() is None
    assert files.cpu_times() == {} and files.filesystems() == []
    assert files.disk_counters() == {} and files.net_counters() == {}
    assert files.temperatures() == {}


@pytest.mark.parametrize(
    "path,text",
    [
        ("proc/loadavg", "garbage\n"),
        ("proc/loadavg", ""),
        ("proc/stat", "cpu0 a b c d e\ncpu1 1 2\ncpux 1 2 3 4 5\n"),
        ("proc/meminfo", "SwapTotal: lots kB\nSwapFree: 1 kB\n"),
        ("proc/meminfo", "SwapTotal: 100 kB\n"),
        ("proc/cpuinfo", "processor : 0\nHardware : BCM2835\nmodel name :   \n"),
        ("proc/diskstats", "254 0 vda x y z\n254 0 vda 1 2 three 4 5 6 seven 8 9\n"),
    ],
)
def test_garbage_in_a_file_is_not_known_rather_than_an_error(tmp_path, path, text):
    files = host_files(tmp_path)
    write(tmp_path / path, text)
    assert files.load() in (None, (0.47, 0.40, 0.29))
    assert files.cpu_times() in ({}, {"0": (100, 1000), "1": (500, 1000)})
    assert files.swap() in (None, (262144 * 1024, 1048576 * 1024))
    assert files.cpu_model() in (None, "Intel(R) N100")
    assert files.disk_counters() in ({}, {"vda": (1024000, 512000), "vdb": (102400, 51200)})
    by_file = {
        "proc/loadavg": files.load(),
        "proc/stat": files.cpu_times() or None,
        "proc/meminfo": files.swap(),
        "proc/cpuinfo": files.cpu_model(),
        "proc/diskstats": files.disk_counters() or None,
    }
    assert by_file[path] is None


def test_the_number_of_items_is_capped(tmp_path):
    make_host(tmp_path, cores=tuple((1, 9) for _ in range(200)))
    for i in range(200):
        write(tmp_path / "sys/class/net" / f"eth{i:03d}" / "statistics/rx_bytes", "5\n")
        write(tmp_path / "sys/class/net" / f"eth{i:03d}" / "statistics/tx_bytes", "5\n")
    files = HostFiles(tmp_path, mountinfo=make_mounts(tmp_path, ()))
    assert len(files.cpu_times()) == 64 and len(files.net_counters()) == 64


def test_the_default_mount_table_is_this_processes_own():
    import inspect

    default = inspect.signature(HostFiles.__init__).parameters["mountinfo"].default
    assert default == Path("/proc/self/mountinfo")
