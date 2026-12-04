"""scripts/setup.sh with fake docker, id and uname on PATH: nothing real runs."""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FAKE_DOCKER = """#!/bin/sh
echo "$*" >>"$FAKE_LOG"
case "$1" in
inspect) echo healthy ;;
volume) [ "${FAKE_VOLUME:-1}" = 1 ] || exit 1 ;;
run) [ -z "${FAKE_FAIL_CHOWN:-}" ] || exit 1 ;;
compose)
	case "$2" in
	config)
        if [ "${3:-}" = --images ]; then echo vegapunk-vegapunk
        else echo "name: ${FAKE_PROJECT:-vegapunk}"; echo "services: {}"; fi
		;;
	esac
	;;
esac
exit 0
"""


def run_setup(
    tmp_path,
    uid="1000",
    gid="1000",
    env_text=None,
    sudo=None,
    volume=True,
    project="vegapunk",
    fail_chown=False,
    check=True,
):
    repo = tmp_path / "repo"
    if not repo.exists():
        (repo / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "setup.sh", repo / "scripts" / "setup.sh")
    if env_text is not None:
        (repo / ".env").write_text(env_text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    scripts = {
        "docker": FAKE_DOCKER,
        "id": f'#!/bin/sh\n[ "$1" = -u ] && echo {uid} || echo {gid}\n',
        "uname": "#!/bin/sh\necho Darwin\n",
        "sleep": "#!/bin/sh\nexit 0\n",
        "nc": "#!/bin/sh\nexit 1\n",
    }
    for name, text in scripts.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "docker.log"
    log.unlink(missing_ok=True)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "FAKE_LOG": str(log),
        "FAKE_VOLUME": "1" if volume else "0",
        "HOME": str(tmp_path),
        "FAKE_PROJECT": project,
        **({"FAKE_FAIL_CHOWN": "1"} if fail_chown else {}),
        **(sudo or {}),
    }
    result = subprocess.run(
        ["sh", "scripts/setup.sh"], cwd=repo, env=env, capture_output=True, text=True
    )
    if check:
        assert result.returncode == 0, result.stderr
    elif result.returncode == 0:
        raise AssertionError("setup should have failed")
    calls = log.read_text().splitlines() if log.exists() else []
    env_file = repo / ".env"
    return (env_file.read_text() if env_file.exists() else ""), calls


def test_writes_the_identity_once(tmp_path):
    text, _ = run_setup(tmp_path)
    assert "VEGAPUNK_UID=1000\n" in text and "VEGAPUNK_GID=1000\n" in text
    again, _ = run_setup(tmp_path)
    assert again == text


def test_uses_sudo_uid_under_sudo(tmp_path):
    text, _ = run_setup(tmp_path, uid="0", gid="0", sudo={"SUDO_UID": "1000", "SUDO_GID": "1001"})
    assert "VEGAPUNK_UID=1000\n" in text and "VEGAPUNK_GID=1001\n" in text


def test_hands_the_data_volume_over_once(tmp_path):
    _, calls = run_setup(tmp_path)
    chown = [i for i, c in enumerate(calls) if "chown -R 1000:1000 /data" in c]
    assert len(chown) == 1
    assert calls[chown[0]].startswith("run --rm --user 0 -v vegapunk_vegapunk-data:/data")
    up = [i for i, c in enumerate(calls) if c.startswith("compose up")]
    assert up and chown[0] < up[0]
    _, calls = run_setup(tmp_path)
    assert not any("chown" in c for c in calls)


def test_failed_hand_over_is_retried(tmp_path):
    text, _ = run_setup(tmp_path, fail_chown=True, check=False)
    assert "VEGAPUNK_UID" not in text
    text, calls = run_setup(tmp_path)
    assert "VEGAPUNK_UID=1000\n" in text
    assert any("chown -R 1000:1000 /data" in c for c in calls)


def test_volume_is_named_after_the_project(tmp_path):
    _, calls = run_setup(tmp_path, project="homelab")
    assert any(c.startswith("run --rm --user 0 -v homelab_vegapunk-data:/data") for c in calls)
    assert "volume inspect homelab_vegapunk-data" in calls


def test_no_chown_without_a_volume(tmp_path):
    _, calls = run_setup(tmp_path, volume=False)
    assert not any("chown" in c for c in calls)


def test_existing_identity_is_kept(tmp_path):
    text, calls = run_setup(tmp_path, env_text="VEGAPUNK_UID=5\nVEGAPUNK_GID=6\n")
    assert text == "VEGAPUNK_UID=5\nVEGAPUNK_GID=6\n"
    assert not any("chown" in c for c in calls)


def test_compose_runs_as_the_identity():
    lines = [line.strip() for line in (ROOT / "compose.yaml").read_text().splitlines()]
    assert 'user: "${VEGAPUNK_UID:-10001}:${VEGAPUNK_GID:-10001}"' in lines
    assert not [line for line in lines if line.startswith(("privileged:", "pid:"))]
    assert os.path.exists(ROOT / "scripts" / "smoke.override.yaml")
