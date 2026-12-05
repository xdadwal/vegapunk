"""The entry point run inside a host-command helper container.

`python -m vegapunk.host.enter --uid N --gid N [--root] [--cwd PATH] -- COMMAND` enters the
host's namespaces through PID 1, changes root to the host's, becomes the user (or stays root
for an approved root command) with no new privileges, and replaces itself with
`/bin/sh -l -c COMMAND`. Any failure before that exits 125 with one line on stderr and never
runs the command; an unknown uid never falls back to root.

The user comes from the host's own /etc/passwd and /etc/group, read after the change of root
and parsed here (no NSS; each at most 4 MiB, the first line for a uid wins), so it works on
hosts without util-linux. `--gid` must be the account's primary group there, else it refuses.
Everything that touches the operating system goes through `os_`, so tests never enter anything.
"""

import ctypes
import os
import sys
from dataclasses import dataclass

NAMESPACES = ("mnt", "uts", "ipc", "net", "pid", "cgroup")
PR_SET_NO_NEW_PRIVS = 38
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
REFUSED = 125
MAX_ACCOUNT_FILE = 4 * 1024 * 1024  # bytes read from /etc/passwd or /etc/group
MAX_ID = 2**32 - 2  # the largest uid or gid the kernel accepts (4294967295 means "none")
# Run after the login shell has read the profile (which may set PATH outright): add the
# standard folders and /snap/bin it left out, and put the time zone back to UTC, the one zone
# Vegapunk uses, so `date`, `ls -l` and `journalctl` print UTC. The command is "$1", never part
# of the script.
SCRIPT = (
    "for d in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin /snap/bin; do "
    'case ":$PATH:" in *":$d:"*) ;; *) PATH="${PATH:+$PATH:}$d";; esac; done; '
    'TZ=UTC; export PATH TZ; eval "$1"'
)


@dataclass(frozen=True)
class Account:
    name: str
    home: str
    gid: int
    groups: tuple[int, ...]
    uid: int = 0


class Refused(Exception):
    """Something stopped the helper before the command; the message is the one stderr line."""


class RealOS:
    """The real calls, looked up when used (`os.setns` is Linux only)."""

    def __getattr__(self, name: str):
        return getattr(os, name)

    @staticmethod
    def path_exists(path: str) -> bool:
        return os.path.exists(path)

    @staticmethod
    def isdir(path: str) -> bool:
        return os.path.isdir(path)

    @staticmethod
    def read_file(path: str) -> str:
        with open(path, "rb") as f:
            data = f.read(MAX_ACCOUNT_FILE + 1)
        if len(data) > MAX_ACCOUNT_FILE:
            raise Refused(f"{path} is too large")
        return data.decode("utf-8", errors="replace")


def _prctl(*args: int) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(*args) != 0:
        raise OSError(ctypes.get_errno(), "prctl failed")
    return 0


def lookup(uid: int, passwd: str, group: str) -> Account:
    """The account with this uid, from the text of a passwd and a group file."""
    for line in passwd.splitlines():
        parts = line.split(":")
        if len(parts) < 6 or not parts[0] or not parts[2].isdigit() or not parts[3].isdigit():
            continue
        if int(parts[2]) != uid:
            continue
        name, gid, home = parts[0], int(parts[3]), parts[5]
        groups = [gid]
        for row in group.splitlines():
            cols = row.split(":")
            members = [m for m in cols[3].split(",") if m] if len(cols) >= 4 else []
            if cols[2:3] and cols[2].isdigit() and name in members:
                if int(cols[2]) not in groups:
                    groups.append(int(cols[2]))
        return Account(name, home, gid, tuple(groups), uid)
    raise Refused(f"uid {uid} doesn't exist on the host")


def environment(account: Account, root: bool, runtime_dir_exists: bool) -> dict[str, str]:
    """The command's whole environment; the login shell's profile may extend PATH. Times are
    UTC (`SCRIPT` sets TZ again after the profile)."""
    env = {
        "HOME": "/root" if root else account.home,
        "USER": account.name,
        "LOGNAME": account.name,
        "SHELL": "/bin/sh",
        "PATH": PATH,
        "TZ": "UTC",
    }
    if runtime_dir_exists:
        run_dir = f"/run/user/{account.uid}"
        env["XDG_RUNTIME_DIR"] = run_dir
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={run_dir}/bus"
    return env


def _number(text: str, what: str) -> int:
    if not text.isascii() or not text.isdigit() or len(text) > 10 or int(text) > MAX_ID:
        raise Refused(f"{what} must be a non-negative number")
    return int(text)


def parse(argv: list[str]) -> tuple[int, int, bool, str | None, str]:
    if "--" not in argv:
        raise Refused("usage: --uid N --gid N [--root] [--cwd PATH] -- COMMAND")
    cut = argv.index("--")
    options, rest = argv[:cut], argv[cut + 1 :]
    if len(rest) != 1 or not rest[0].strip():
        raise Refused("the command must be one non-empty argument after --")
    values: dict[str, str] = {}
    root = False
    i = 0
    while i < len(options):
        flag = options[i]
        if flag == "--root":
            root = True
            i += 1
        elif flag in ("--uid", "--gid", "--cwd") and i + 1 < len(options):
            values[flag] = options[i + 1]
            i += 2
        else:
            raise Refused(f"unknown or incomplete option {flag}")
    if "--uid" not in values or "--gid" not in values:
        raise Refused("--uid and --gid are required")
    uid, gid = _number(values["--uid"], "uid"), _number(values["--gid"], "gid")
    return uid, gid, root, values.get("--cwd"), rest[0]


def _enter(os_) -> None:
    fds = [os_.open(f"/proc/1/ns/{name}", os.O_RDONLY) for name in NAMESPACES]
    for fd in fds:
        os_.setns(fd, 0)
    for fd in fds:
        os_.close(fd)
    os_.chroot("/proc/1/root")
    os_.chdir("/")


def _folder(os_, cwd: str | None, home: str, root: bool) -> str:
    """The folder to start in, checked as the user the command runs as."""
    for path in (cwd, None if root else home):
        if (
            path
            and path.startswith("/")
            and os_.isdir(path)
            and (root or os_.access(path, os.X_OK))
        ):
            return path
    return "/"


REAL_OS = RealOS()


def main(argv: list[str], *, os_=REAL_OS, prctl=_prctl) -> int:
    try:
        uid, gid, root, cwd, command = parse(argv)
        _enter(os_)
        if root:
            account = Account("root", "/root", 0, (0,), 0)
        else:
            account = lookup(uid, os_.read_file("/etc/passwd"), os_.read_file("/etc/group"))
            if gid != account.gid:
                raise Refused(
                    f"gid {gid} isn't uid {uid}'s group on the host; "
                    f"set VEGAPUNK_GID={account.gid} in .env and run `docker compose up -d`"
                )
            os_.setgroups(list(account.groups))
            os_.setgid(account.gid)
            os_.setuid(uid)
            prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
        env = environment(account, root, os_.path_exists(f"/run/user/{account.uid}"))
        os_.chdir(_folder(os_, cwd, account.home, root))
        os_.execve("/bin/sh", ["sh", "-l", "-c", SCRIPT, "sh", command], env)
        return 0  # only a fake returns; the real execve replaces this process
    except Refused as e:
        print(e, file=sys.stderr)
    except OSError as e:
        print(f"Couldn't enter the host: {e}", file=sys.stderr)
    return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
