import argparse
import asyncio
import getpass
import os
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from vegapunk.auth import admin as admin_store
from vegapunk.auth import sessions
from vegapunk.config import load_settings
from vegapunk.db import connect, transaction


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def reset_password(read_password: Callable[[str], str]) -> int:
    settings = load_settings()
    if not settings.db_path.exists():
        return _fail(f"No Vegapunk database found in {settings.data_dir}. Start Vegapunk first.")
    conn = connect(settings.db_path)
    try:
        if admin_store.get_admin(conn) is None:
            return _fail("There is no admin account yet. Open Vegapunk in a browser to create one.")
        password = read_password("New password: ")
        if password != read_password("Confirm new password: "):
            return _fail("The two passwords don't match.")
        if len(password) < admin_store.MIN_PASSWORD_LENGTH:
            return _fail(
                f"The password must be at least {admin_store.MIN_PASSWORD_LENGTH} characters."
            )
        with transaction(conn):
            admin_store.set_password(conn, password, datetime.now(UTC))
            sessions.delete_all_sessions(conn)
            sessions.clear_failures(conn)
    finally:
        conn.close()
    print("Password reset. Everyone was signed out.")
    return 0


def show_version() -> int:
    try:
        version = metadata.version("vegapunk")
    except metadata.PackageNotFoundError:
        return _fail("Vegapunk is not installed as a package, so its version is unknown.")
    print(f"Vegapunk {version}")
    return 0


def run_evals(args: argparse.Namespace, make_agent: Callable[..., Any] | None = None) -> int:
    """Run eval scenarios against the AI provider. The data directory is only read (and its
    `evals/` folder written); every run happens in a throwaway directory."""
    # Imported here: the other commands must not pay for the agent's imports.
    from vegapunk.ai.operator import default_make_agent
    from vegapunk.evals import report
    from vegapunk.evals.run import run_scenarios
    from vegapunk.evals.scenario import ScenarioError, select
    from vegapunk.evals.seed import SourceError, read_source

    try:
        scenarios = select(args.scenario)
    except ScenarioError as exc:
        return _fail(str(exc))
    if args.list:
        for s in scenarios:
            print(f"{s.name:<20} {s.description}")
        return 0
    if args.repeat < 1 or args.repeat > 50:
        return _fail("--repeat must be from 1 to 50.")
    api_key = None
    if args.api_key_env:
        api_key = os.environ.get(args.api_key_env, "").strip()
        if not api_key:
            return _fail(f"The environment variable {args.api_key_env} is not set.")
    data_dir = Path(args.data_dir) if args.data_dir else load_settings().data_dir
    started = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="vegapunk-eval-") as scratch:
        try:
            source = read_source(
                data_dir,
                Path(scratch) / "source",
                base_url=args.base_url,
                model=args.model,
                api_key=api_key,
            )
        except SourceError as exc:
            return _fail(str(exc))
        print(
            f"Running {len(scenarios)} scenario(s) x {args.repeat} with {source.config.model} "
            f"at {source.config.base_url}. This calls your provider and uses tokens.",
            file=sys.stderr,
        )
        results = asyncio.run(
            run_scenarios(
                scenarios,
                source,
                Path(scratch) / "runs",
                repeat=args.repeat,
                make_agent=make_agent or default_make_agent,
                progress=lambda text: print(text, file=sys.stderr),
            )
        )
    report.print_table(results, sys.stdout)
    payload = report.to_json(
        results, source, repeat=args.repeat, started_at=started, finished_at=datetime.now(UTC)
    )
    path = Path(args.out) if args.out else report.result_path(data_dir, started)
    try:
        report.write_json(payload, path)
    except OSError as exc:
        return _fail(f"Couldn't write the result to {path}: {exc.strerror}")
    print(f"Result written to {path}")
    return 0 if payload["passed"] else 1


def _eval_parser(commands) -> None:
    p = commands.add_parser(
        "eval",
        help="replay known problems against your AI provider and score the answers",
        description="Runs eval scenarios against the AI provider saved in Settings (or the "
        "one given here). Each run uses tokens. Nothing in the data directory is changed "
        "except its evals/ folder, where results are kept.",
    )
    p.add_argument(
        "--scenario",
        action="append",
        metavar="NAME",
        help="a scenario's name or a path to a scenario file; repeat for more (default: all)",
    )
    p.add_argument("--repeat", type=int, default=1, help="runs of each scenario (default 1)")
    p.add_argument("--data-dir", help="the data directory to read settings from")
    p.add_argument("--base-url", help="use this provider instead of the saved one")
    p.add_argument("--model", help="use this model instead of the saved one")
    p.add_argument(
        "--api-key-env", metavar="VAR", help="read the API key from this environment variable"
    )
    p.add_argument("--out", help="write the JSON result here instead of <data dir>/evals/")
    p.add_argument("--list", action="store_true", help="list the scenarios and stop")


def main(
    argv: list[str] | None = None,
    *,
    read_password: Callable[[str], str] = getpass.getpass,
    make_agent: Callable[..., Any] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m vegapunk")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("reset-password", help="set a new admin password from the host")
    commands.add_parser("version", help="print the Vegapunk version")
    _eval_parser(commands)
    args = parser.parse_args(argv)
    if args.command == "version":
        return show_version()
    if args.command == "eval":
        return run_evals(args, make_agent)
    return reset_password(read_password)


if __name__ == "__main__":
    raise SystemExit(main())
