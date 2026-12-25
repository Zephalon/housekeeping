"""Sorts videos from an inbox on this machine onto the NAS.

Made for every minute: as long as the inbox holds no finished video, the NAS is not touched and can sleep."""

import sys
import time
from dataclasses import dataclass
from pathlib import Path

import file_rename
from common import JobError, log, run


@dataclass(frozen=True)
class Settings(file_rename.Settings):
    duplicates: str = "_duplicates"  # folder in the inbox for videos that already exist on the NAS


def main(settings: Settings, dry_run: bool) -> str:
    if not settings.inbox.is_dir():
        raise JobError(f"{settings.inbox} is not available")
    if not any(time.time() - file.stat().st_mtime >= settings.min_age_seconds
               for file in file_rename.find_videos(settings.inbox)):
        return "0 files moved, 0 skipped"

    # Without the NAS the videos would end up below its empty mount point, on the same disk
    for folder in (settings.series, settings.other):
        if not folder.is_dir():
            raise JobError(f"{folder} is not available")
    message = file_rename.main(settings, dry_run)

    # Whatever is left is already on the NAS. In the inbox it would wake the NAS every minute
    for file in file_rename.find_videos(settings.inbox):
        target = file_rename.new_path(file, settings)
        if target.exists():
            log.info(f"{target.name} already exists on the NAS")
            file_rename.move(file, settings.inbox / settings.duplicates / file.name, dry_run)
    return message


if __name__ == "__main__":
    # Both jobs sort into the same folders, so they share a lock
    sys.exit(run(__file__, Settings, main, lock=file_rename.__file__))
