"""The helper's entry point, tested with a recording fake: nothing here enters a namespace."""

import pytest

from vegapunk.host import enter

PASSWD = "root:x:0:0:root:/root:/bin/bash\nalice:x:1000:1000:Alice:/home/alice:/bin/zsh\nbad line\n"
GROUP = "root:x:0:\nalice:x:1000:\ndocker:x:998:alice,bob\nother:x:5:bob\n"
FILES = {"/etc/passwd": PASSWD, "/etc/group": GROUP}


class FakeOS:
    def __init__(self, existing=(), enterable=(), files=None, fail=None):
        self.calls = []
        self.existing = set(existing)
        self.enterable = set(enterable)
        self.files = FILES if files is None else files
        self.fail = fail

    def _rec(self, name, *args):
        self.calls.append((name, *args))
        if self.fail == name:
            raise OSError("denied")

    def open(self, path, flags):
        self._rec("open", path)
        return len(self.calls)

    def close(self, fd):
        pass

    def setns(self, fd, nstype):
        self._rec("setns", fd)

    def chroot(self, path):
        self._rec("chroot", path)

    def chdir(self, path):
        self._rec("chdir", path)

    def setgroups(self, groups):
        self._rec("setgroups", tuple(groups))

    def setgid(self, gid):
        self._rec("setgid", gid)

    def setuid(self, uid):
        self._rec("setuid", uid)

    def execve(self, path, args, env):
        self._rec("execve", path, list(args), env)

    def path_exists(self, path):
        return path in self.existing

    def isdir(self, path):
        return path in self.existing

    def access(self, path, mode):
        return path in self.enterable

    def read_file(self, path):
        self._rec("read", path)
        return self.files[path]

    def names(self):
        return [c[0] for c in self.calls]


class Prctl:
    def __init__(self, log):
        self.log = log

    def __call__(self, *args):
        self.log.append(("prctl", *args))
        return 0


def run(argv, os_):
    prctl = Prctl(os_.calls)
    return enter.main(argv, os_=os_, prctl=prctl)


def test_lookup_reads_the_hosts_files():
    account = enter.lookup(1000, PASSWD, GROUP)
    assert (account.name, account.home, account.gid) == ("alice", "/home/alice", 1000)
    assert account.groups == (1000, 998)


def test_unknown_uid_is_refused(capsys):
    fake = FakeOS()
    assert run(["--uid", "501", "--gid", "501", "--", "id"], fake) == 125
    assert "uid 501 doesn't exist on the host" in capsys.readouterr().err
    assert "setuid" not in fake.names() and "execve" not in fake.names()


def test_user_command_order():
    fake = FakeOS(existing={"/srv"}, enterable={"/srv"})
    assert run(["--uid", "1000", "--gid", "1000", "--cwd", "/srv", "--", "ls"], fake) == 0
    names = fake.names()
    opens = [c[1] for c in fake.calls if c[0] == "open"]
    assert opens == [f"/proc/1/ns/{n}" for n in ("mnt", "uts", "ipc", "net", "pid", "cgroup")]
    assert names[:6] == ["open"] * 6  # all opened before the first setns
    assert names.count("setns") == 6
    tail = names[names.index("chroot") :]
    assert fake.calls[names.index("chroot")] == ("chroot", "/proc/1/root")
    assert tail[:2] == ["chroot", "chdir"]
    assert [
        n for n in tail if n in ("read", "setgroups", "setgid", "setuid", "prctl", "execve")
    ] == [
        "read",
        "read",
        "setgroups",
        "setgid",
        "setuid",
        "prctl",
        "execve",
    ]
    assert ("setgroups", (1000, 998)) in fake.calls
    assert ("prctl", 38, 1, 0, 0, 0) in fake.calls
    assert names.index("prctl") < names.index("chdir", names.index("prctl"))
    exe = fake.calls[-1]
    assert exe[:3] == ("execve", "/bin/sh", ["sh", "-l", "-c", enter.SCRIPT, "sh", "ls"])
    assert fake.calls[-2] == ("chdir", "/srv")
    assert exe[3]["HOME"] == "/home/alice" and exe[3]["USER"] == "alice"


def test_root_command_does_not_switch():
    fake = FakeOS(existing={"/srv"})
    assert run(["--uid", "0", "--gid", "0", "--root", "--cwd", "/srv", "--", "id"], fake) == 0
    assert not {"setuid", "setgid", "setgroups", "prctl"} & set(fake.names())
    exe = fake.calls[-1]
    assert exe[3]["HOME"] == "/root" and fake.calls[-2] == ("chdir", "/srv")
    fake = FakeOS()
    run(["--uid", "0", "--gid", "0", "--root", "--cwd", "/gone", "--", "id"], fake)
    assert fake.calls[-2] == ("chdir", "/")


def test_environment():
    account = enter.lookup(1000, PASSWD, GROUP)
    env = enter.environment(account, False, False)
    assert set(env) == {"HOME", "USER", "LOGNAME", "SHELL", "PATH", "TZ"}
    assert env["TZ"] == "UTC"  # every time Vegapunk handles is UTC
    assert env["PATH"] == "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
    assert env["SHELL"] == "/bin/sh"
    env = enter.environment(account, False, True)
    assert env["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    assert enter.environment(account, True, True)["HOME"] == "/root"


def test_runtime_dir_only_when_present():
    fake = FakeOS(existing={"/run/user/1000"})
    run(["--uid", "1000", "--gid", "1000", "--", "x"], fake)
    assert fake.calls[-1][3]["XDG_RUNTIME_DIR"] == "/run/user/1000"
    fake = FakeOS()
    run(["--uid", "1000", "--gid", "1000", "--", "x"], fake)
    assert "XDG_RUNTIME_DIR" not in fake.calls[-1][3]


def test_cwd_falls_back_to_home():
    fake = FakeOS(existing={"/srv", "/home/alice"}, enterable={"/home/alice"})
    run(["--uid", "1000", "--gid", "1000", "--cwd", "/srv", "--", "x"], fake)
    assert fake.calls[-2] == ("chdir", "/home/alice")
    fake = FakeOS()
    run(["--uid", "1000", "--gid", "1000", "--cwd", "/nope", "--", "x"], fake)
    assert fake.calls[-2] == ("chdir", "/")


@pytest.mark.parametrize("step", ["setns", "chroot", "setuid", "setgid", "setgroups", "execve"])
def test_a_failed_step_never_runs_the_command(step, capsys):
    fake = FakeOS(fail=step)
    assert run(["--uid", "1000", "--gid", "1000", "--", "id"], fake) == 125
    assert "Couldn't enter the host" in capsys.readouterr().err
    if step != "execve":
        assert "execve" not in fake.names()


@pytest.mark.parametrize(
    "argv",
    [
        ["--uid", "x", "--gid", "1", "--", "id"],
        ["--uid", "-1", "--gid", "1", "--", "id"],
        ["--uid", "1", "--gid", "1", "--", ""],
        ["--uid", "1", "--gid", "1"],
        ["--uid", "1", "--", "id"],
        ["--bogus", "--", "id"],
    ],
)
def test_bad_arguments_are_refused(argv, capsys):
    fake = FakeOS()
    assert run(argv, fake) == 125
    assert fake.calls == []
    assert capsys.readouterr().err.count("\n") == 1


def test_command_is_a_positional_argument_after_the_profile():
    fake = FakeOS()
    run(["--uid", "1000", "--gid", "1000", "--", "echo $HOME; rm 'x'"], fake)
    argv = fake.calls[-1][2]
    assert argv[:3] == ["sh", "-l", "-c"] and argv[4:] == ["sh", "echo $HOME; rm 'x'"]
    script = argv[3]
    assert "echo $HOME" not in script
    for folder in ("/usr/local/sbin", "/usr/sbin", "/sbin", "/snap/bin"):
        assert folder in script
    assert script.rstrip().endswith('eval "$1"')


def test_an_empty_name_or_a_trailing_comma_grants_no_member_less_group():
    passwd = ":x:1000:1000::/home/nobody:/bin/sh\nalice:x:1001:1001::/home/alice:/bin/sh\n"
    group = "root:x:0:\ndocker:x:998:\nsudo:x:27:bob,\nalice:x:1001:\nops:x:7:,alice\n"
    with pytest.raises(enter.Refused):
        enter.lookup(1000, passwd, group)  # a line with no name is skipped
    account = enter.lookup(1001, passwd, group)
    assert account.groups == (1001, 7)  # never root, docker or sudo


def test_an_empty_path_after_the_profile_gets_no_leading_colon():
    import subprocess

    out = subprocess.run(
        ["/bin/sh", "-c", enter.SCRIPT, "sh", 'printf %s "$PATH"'],
        env={"PATH": ""},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out == enter.PATH
    kept = subprocess.run(
        ["/bin/sh", "-c", enter.SCRIPT, "sh", 'printf %s "$PATH"'],
        env={"PATH": "/opt/x:/usr/bin"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert kept.startswith("/opt/x:/usr/bin:/usr/local/sbin") and "::" not in kept


def test_a_profile_that_sets_a_zone_is_put_back_to_utc():
    import subprocess

    out = subprocess.run(
        ["/bin/sh", "-c", enter.SCRIPT, "sh", 'printf %s "$TZ"; date +%Z'],
        env={"PATH": "/usr/bin:/bin", "TZ": "Asia/Kolkata"},  # as a profile may leave it
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out == "UTCUTC\n"


def test_root_gets_root_s_runtime_folder_not_the_uids():
    argv = ["--uid", "1000", "--gid", "1000", "--root", "--", "x"]
    fake = FakeOS(existing={"/run/user/1000"})
    run(argv, fake)
    env = fake.calls[-1][3]
    assert "XDG_RUNTIME_DIR" not in env and "DBUS_SESSION_BUS_ADDRESS" not in env
    fake = FakeOS(existing={"/run/user/0", "/run/user/1000"})
    run(argv, fake)
    env = fake.calls[-1][3]
    assert env["XDG_RUNTIME_DIR"] == "/run/user/0"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/0/bus"
    assert env["USER"] == "root" and env["LOGNAME"] == "root" and env["HOME"] == "/root"


@pytest.mark.parametrize("bad", ["٣", "１２", "9" * 5000, "4294967296", "1" * 11])
def test_odd_or_huge_numbers_are_refused_with_one_line(bad, capsys):
    for argv in (
        ["--uid", bad, "--gid", "1", "--", "id"],
        ["--uid", "1", "--gid", bad, "--", "id"],
    ):
        fake = FakeOS()
        assert run(argv, fake) == 125
        assert fake.calls == []
    assert capsys.readouterr().err.count("\n") == 2


def test_a_gid_that_is_not_the_accounts_primary_group_is_refused(capsys):
    fake = FakeOS()
    assert run(["--uid", "1000", "--gid", "20", "--", "id"], fake) == 125
    err = capsys.readouterr().err
    assert "gid 20 isn't uid 1000's group on the host" in err
    assert "set VEGAPUNK_GID=1000 in .env" in err and "docker compose up -d" in err
    assert len(err.strip().splitlines()) == 1
    assert not {"setgroups", "setgid", "setuid", "execve"} & set(fake.names())
    # root requests don't use the gid
    assert run(["--uid", "0", "--gid", "20", "--root", "--", "id"], FakeOS()) == 0


def test_a_huge_passwd_or_group_is_refused(tmp_path, capsys):
    big = tmp_path / "passwd"
    big.write_bytes(b"#" * (enter.MAX_ACCOUNT_FILE + 1))
    with pytest.raises(enter.Refused, match="too large"):
        enter.RealOS.read_file(str(big))
    ok = tmp_path / "ok"
    ok.write_bytes(b"#" * enter.MAX_ACCOUNT_FILE)
    assert len(enter.RealOS.read_file(str(ok))) == enter.MAX_ACCOUNT_FILE
    fake = FakeOS(files={"/etc/passwd": PASSWD, "/etc/group": GROUP})

    def too_big(path):
        raise enter.Refused(f"{path} is too large")

    fake.read_file = too_big
    assert run(["--uid", "1000", "--gid", "1000", "--", "id"], fake) == 125
    assert "too large" in capsys.readouterr().err
    assert "execve" not in fake.names()


def test_a_failed_prctl_never_runs_the_command(capsys):
    fake = FakeOS()

    def boom(*args):
        raise OSError("prctl failed")

    assert enter.main(["--uid", "1000", "--gid", "1000", "--", "id"], os_=fake, prctl=boom) == 125
    assert "Couldn't enter the host" in capsys.readouterr().err
    assert "execve" not in fake.names()


def test_the_first_of_two_passwd_lines_for_a_uid_wins():
    passwd = "first:x:1000:1000::/home/first:/bin/sh\nsecond:x:1000:1000::/home/second:/bin/sh\n"
    assert enter.lookup(1000, passwd, "").name == "first"
