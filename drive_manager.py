"""Deletes the oldest files of a folder until enough space is free on the drive."""

import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from common import JobError, log, run

GIB = 1024**3
DAY = 24 * 60 * 60


@dataclass(frozen=True)
class Settings:
    drive: Path
    folder: Path
    required_free_gib: float
    max_age_days: float = 0  # 0 = never delete because of age
    min_age_minutes: float = 10
    recursive: bool = False


class File(NamedTuple):
    path: Path
    size: int
    age: float  # in seconds


def collect_files(settings: Settings) -> list[File]:
    """Returns all files that may be deleted, oldest first."""
    now = time.time()
    files = []
    for path in settings.folder.rglob("*") if settings.recursive else settings.folder.iterdir():
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        files.append(File(path, stat.st_size, now - stat.st_mtime))
    return sorted(
        (file for file in files if file.age >= settings.min_age_minutes * 60), key=lambda file: file.age, reverse=True
    )


def select_files(files: list[File], bytes_to_free: float, max_age_days: float) -> list[File]:
    """Picks expired files and, if that is not enough, the oldest others. Expects the oldest file first."""
    selected = []
    for file in files:
        expired = max_age_days > 0 and file.age >= max_age_days * DAY
        if not expired and bytes_to_free <= 0:
            break
        selected.append(file)
        bytes_to_free -= file.size
    return selected


def main(settings: Settings, dry_run: bool) -> str:
    # Without this check a missing drive would mean cleaning up the system disk
    if not settings.drive.is_mount():
        raise JobError(f"{settings.drive} is not mounted")
    if not settings.folder.resolve().is_relative_to(settings.drive.resolve()):
        raise JobError(f"{settings.folder} is not on {settings.drive}")

    usage = shutil.disk_usage(settings.drive)
    required = settings.required_free_gib * GIB
    if required >= usage.total:
        raise JobError(f"required_free_gib exceeds the size of the drive ({usage.total / GIB:.0f} GiB)")

    freed = failed = 0
    for file in select_files(collect_files(settings), required - usage.free, settings.max_age_days):
        log.info(f"{'Would delete' if dry_run else 'Deleting'} {file.path} "
                 f"({file.size / GIB:.2f} GiB, {file.age / DAY:.0f} days old)")
        try:
            if not dry_run:
                file.path.unlink()
            freed += file.size
        except OSError as error:
            log.error(f"Could not delete {file.path}: {error}")
            failed += 1

    if failed:
        raise JobError(f"{failed} files could not be deleted")
    free = usage.free + freed
    if free < required:
        raise JobError(f"only {free / GIB:.0f} of {settings.required_free_gib:.0f} GiB free, nothing left to delete")
    return f"{freed / GIB:.1f} GiB deleted, {free / GIB:.0f} GiB free"


if __name__ == "__main__":
    sys.exit(run(__file__, Settings, main))
