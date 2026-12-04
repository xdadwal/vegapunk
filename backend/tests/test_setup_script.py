"""scripts/setup.sh with fake docker, id and uname on PATH: nothing real runs."""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAST: dict = {}  # the last run's CompletedProcess, for its output

FAKE_DOCKER = """#!/bin/sh
echo "$*" >>"$FAKE_LOG"
case "$1" in
inspect) echo healthy ;;
volume)
	case "$2" in
	inspect) [ "${FAKE_VOLUME:-1}" = 1 ] || exit 1 ;;
	esac
	;;
run) [ -z "${FAKE_FAIL_CHOWN:-}" ] || exit 1 ;;
ps) [ -z "${FAKE_RUNNING:-}" ] || echo vegapunk ;;
compose)
	case "$2" in
	build) [ -z "${FAKE_FAIL_BUILD:-}" ] || exit 1 ;;
	up) [ -z "${FAKE_FAIL_UP:-}" ] || exit 1 ;;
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
    primary_gid=None,
    env_text=None,
    sudo=None,
    volume=True,
    project="vegapunk",
    fail_chown=False,
    fail_build=False,
    fail_up=False,
    running=False,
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
        "id": (
            "#!/bin/sh\n"
            f'case "$1" in -u) echo {uid} ;; -un) echo user{uid} ;; '
            f'-g) if [ -n "${{2:-}}" ]; then echo {primary_gid or gid}; else echo {gid}; fi ;; '
            f"*) echo {gid} ;; esac\n"
        ),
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
        **({"FAKE_FAIL_UP": "1"} if fail_up else {}),
        **({"FAKE_FAIL_BUILD": "1"} if fail_build else {}),
        **({"FAKE_RUNNING": "1"} if running else {}),
        **(sudo or {}),
    }
    result = subprocess.run(
        ["sh", "scripts/setup.sh"], cwd=repo, env=env, capture_output=True, text=True
    )
    LAST["result"] = result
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
    text, _ = run_setup(
        tmp_path,
        uid="0",
        gid="0",
        primary_gid="1001",
        sudo={"SUDO_UID": "1000", "SUDO_GID": "1001"},
    )
    assert "VEGAPUNK_UID=1000\n" in text and "VEGAPUNK_GID=1001\n" in text


def test_saves_the_accounts_primary_group_not_the_process_group(tmp_path):
    # a newgrp or sg shell: the process's gid (20) is not the account's group (1000)
    text, calls = run_setup(tmp_path, uid="1000", gid="20", primary_gid="1000")
    assert "VEGAPUNK_GID=1000\n" in text
    assert any("chown -R 1000:1000 /data" in c for c in calls)


def test_a_failure_after_stopping_says_it_is_still_stopped(tmp_path):
    run_setup(tmp_path, running=True, fail_chown=True, check=False)
    err = LAST["result"].stderr
    assert "Vegapunk was stopped and is still stopped" in err
    assert "docker compose start" in err


def test_no_stopped_message_when_nothing_was_stopped(tmp_path):
    run_setup(tmp_path, fail_chown=True, check=False)
    assert "still stopped" not in LAST["result"].stderr


def test_a_failed_start_after_stopping_says_it_is_still_stopped(tmp_path):
    run_setup(tmp_path, running=True, fail_up=True, check=False)
    assert "is still stopped" in LAST["result"].stderr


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


def test_a_fresh_install_creates_the_volume_and_hands_it_over(tmp_path):
    _, calls = run_setup(tmp_path, volume=False, project="homelab")
    create = [i for i, c in enumerate(calls) if c.startswith("volume create")]
    assert len(create) == 1
    # Labelled as Compose labels its own, so compose adopts it without a warning.
    assert calls[create[0]] == (
        "volume create --label com.docker.compose.project=homelab "
        "--label com.docker.compose.volume=vegapunk-data homelab_vegapunk-data"
    )
    chown = [i for i, c in enumerate(calls) if "chown -R 1000:1000 /data" in c]
    up = [i for i, c in enumerate(calls) if c.startswith("compose up")]
    assert len(chown) == 1 and create[0] < chown[0] < up[0]
    assert calls[chown[0]].startswith("run --rm --user 0 -v homelab_vegapunk-data:/data")
    # Docker gives an empty volume the image's owner again on every start: a file keeps it
    # from being empty, so the hand-over sticks.
    assert "touch /data/.vegapunk-owner && chown -R 1000:1000 /data" in calls[chown[0]]


def test_a_uid_that_is_not_a_number_is_refused(tmp_path):
    text, calls = run_setup(
        tmp_path, uid="0", gid="0", sudo={"SUDO_UID": "1000;x", "SUDO_GID": "1"}, check=False
    )
    assert "VEGAPUNK_UID" not in text and not any("chown" in c for c in calls)


def test_a_uid_with_extra_colons_is_refused(tmp_path):
    text, calls = run_setup(
        tmp_path, uid="0", gid="0", sudo={"SUDO_UID": "1", "SUDO_GID": "2:3"}, check=False
    )
    assert "VEGAPUNK_UID" not in text and not any("chown" in c for c in calls)
    text, calls = run_setup(
        tmp_path / "b", uid="0", gid="0", sudo={"SUDO_UID": "1:2", "SUDO_GID": "3"}, check=False
    )
    assert "VEGAPUNK_UID" not in text and not any("chown" in c for c in calls)


def test_the_image_is_built_once_and_visibly(tmp_path):
    _, calls = run_setup(tmp_path)
    assert calls.count("compose build") == 1
    up = [c for c in calls if c.startswith("compose up")]
    assert up and all("--build" not in c for c in up)
    run_setup(tmp_path / "again", env_text="VEGAPUNK_UID=5\nVEGAPUNK_GID=6\n")
    _, calls = run_setup(tmp_path / "again")
    assert calls.count("compose build") == 1  # an existing identity still builds, once


def test_a_failed_build_stops_setup_and_saves_nothing(tmp_path):
    text, calls = run_setup(tmp_path, fail_build=True, check=False)
    assert "VEGAPUNK_UID" not in text
    assert not any("chown" in c or c.startswith("compose up") for c in calls)
    assert "Building the image failed" in LAST["result"].stderr


def test_a_failed_hand_over_stops_setup(tmp_path):
    text, calls = run_setup(tmp_path, fail_chown=True, check=False)
    assert "VEGAPUNK_UID" not in text
    assert not any(c.startswith("compose up") for c in calls)
    assert "Nothing was saved" in LAST["result"].stderr


def test_a_running_vegapunk_is_stopped_before_the_hand_over(tmp_path):
    _, calls = run_setup(tmp_path, running=True)
    stop = calls.index("compose stop")
    chown = [i for i, c in enumerate(calls) if "chown -R" in c]
    up = [i for i, c in enumerate(calls) if c.startswith("compose up")]
    assert stop < chown[0] < up[0]
    _, calls = run_setup(tmp_path / "idle")
    assert "compose stop" not in calls


def test_an_existing_volume_is_not_created_again(tmp_path):
    _, calls = run_setup(tmp_path)
    assert not any(c.startswith("volume create") for c in calls)


def test_root_identity_is_warned_about(tmp_path):
    text, _ = run_setup(tmp_path, uid="0", gid="0")
    assert "VEGAPUNK_UID=0\n" in text
    out = LAST["result"].stdout + LAST["result"].stderr
    assert "root" in out and "no per-command" in out
    run_setup(tmp_path / "other", uid="1000", gid="1000")
    assert "no per-command" not in LAST["result"].stdout + LAST["result"].stderr


def test_existing_identity_is_kept(tmp_path):
    text, calls = run_setup(tmp_path, env_text="VEGAPUNK_UID=5\nVEGAPUNK_GID=6\n")
    assert text == "VEGAPUNK_UID=5\nVEGAPUNK_GID=6\n"
    assert not any("chown" in c for c in calls)


def test_compose_runs_as_the_identity():
    lines = [line.strip() for line in (ROOT / "compose.yaml").read_text().splitlines()]
    assert 'user: "${VEGAPUNK_UID:-10001}:${VEGAPUNK_GID:-10001}"' in lines
    assert not [line for line in lines if line.startswith(("privileged:", "pid:"))]
    assert os.path.exists(ROOT / "scripts" / "smoke.override.yaml")
