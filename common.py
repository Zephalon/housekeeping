"""Shared by all jobs: configuration, logging, locking and status files."""

import argparse
import dataclasses
import fcntl
import json
import logging
import sys
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"

log = logging.getLogger("housekeeping")


class JobError(Exception):
    """An expected failure, such as a missing drive. Reported without a traceback."""


def load_settings(config_file: Path, job: str, settings_class: type):
    """Reads the section of a job. Unknown and missing keys are errors, so a typo never goes unnoticed."""
    try:
        section = tomllib.loads(config_file.read_text(encoding="utf-8"))[job]
    except FileNotFoundError:
        raise JobError(f"{config_file} is missing, copy config.example.toml and adjust it") from None
    except tomllib.TOMLDecodeError as error:
        raise JobError(f"{config_file} is invalid: {error}") from None
    except KeyError:
        raise JobError(f"{config_file} has no section [{job}]") from None

    converters = {Path: Path, list[Path]: lambda paths: [Path(path) for path in paths]}
    types = {field.name: field.type for field in dataclasses.fields(settings_class)}
    try:
        return settings_class(**{
            key: converters.get(types.get(key), lambda value: value)(value) for key, value in section.items()
        })
    except TypeError as error:
        raise JobError(f"[{job}] in {config_file}: {error}") from None


def status_file(job: str) -> Path:
    return STATE_DIR / f"{job}.status.json"


def read_status(job: str) -> dict | None:
    """Returns the result of the last run, or None if there was none."""
    try:
        return json.loads(status_file(job).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def write_status(job: str, state: str, message: str) -> None:
    """Same format as backup.sh: {"state": "ok|failed", "time": <unix time>, "message": "..."}"""
    STATE_DIR.mkdir(exist_ok=True)
    status = {"state": state, "time": int(time.time()), "message": message}
    # Written in place: a container that mounts this single file would not notice a replaced one
    status_file(job).write_text(json.dumps(status) + "\n", encoding="utf-8")


def run(script: str, settings_class: type, task: Callable[..., str], argv: list[str] | None = None,
        lock: str | None = None) -> int:
    """Runs task(settings, dry_run) once and returns the exit code. The task returns a short summary.

    Jobs with the same lock file never run at the same time, the default is the script itself."""
    job = Path(script).stem
    parser = argparse.ArgumentParser(prog=f"{job}.py", description=sys.modules[task.__module__].__doc__)
    parser.add_argument("--config", type=Path, default=BASE_DIR / "config.toml")
    parser.add_argument("--dry-run", action="store_true", help="only show what would happen")
    args = parser.parse_args(argv)

    # Debug messages would repeat on every run and flood the log, so only show them to a person
    level = logging.DEBUG if args.dry_run or sys.stdout.isatty() else logging.INFO
    logging.basicConfig(level=level, format=f"%(asctime)s {job} %(levelname)s %(message)s", stream=sys.stdout)

    # A script serves as lock file, so there is nothing to create, clean up or own
    with open(lock or script, encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("Still running, skipping this start")
            return 0

        try:
            state, message = "ok", task(load_settings(args.config, job, settings_class), args.dry_run)
        except Exception as error:
            state, message = "failed", str(error) or type(error).__name__
            log.error(message, exc_info=not isinstance(error, (JobError, OSError)))

        if args.dry_run:
            log.info(f"Dry run, nothing was changed: {message}")
        else:
            write_status(job, state, message)
            if state == "ok":
                log.debug(message)
    return int(state != "ok")
