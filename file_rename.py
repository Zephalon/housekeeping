"""Gives video files from an inbox clean names and sorts them into series and everything else."""

import errno
import re
import shutil
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from common import JobError, log, run

VIDEO_EXTENSIONS = {".mp4", ".mkv"}
SEPARATORS = str.maketrans("._+", "   ")
EPISODE = re.compile(r"s(\d{1,2})e(\d{1,3})(?!\d)", re.IGNORECASE)
RESOLUTION = re.compile(r"\b(360|480|720|1080|2160)p?\b", re.IGNORECASE)
RENAMED_EPISODE = re.compile(r"(.+?) S\d{2}E\d{2,3}$")
# str.title() turns "don't" into "Don'T" and "2nd" into "2Nd"
WRONG_CAPITAL = re.compile(r"(?<=\w['’])(?:S|T|D|M|Ll|Re|Ve)\b|(?<=\d)(?:St|Nd|Rd|Th)\b")


@dataclass(frozen=True)
class Settings:
    inbox: Path
    series: Path
    other: Path
    min_age_seconds: float = 15  # skip files that are still being copied
    unknown_series: str = "Unknown Series"  # used if there is no name in front of the episode number


def title_case(text: str) -> str:
    return WRONG_CAPITAL.sub(lambda ending: ending[0].lower(), text.strip(" -").title())


def new_path(file: Path, settings: Settings) -> Path:
    """Returns where a file from the inbox belongs."""
    name = " ".join(file.stem.translate(SEPARATORS).split())
    extension = file.suffix.lower()

    if episode := EPISODE.search(name):
        show = title_case(name[:episode.start()].removeprefix("Watch ")) or settings.unknown_series
        season, number = (part.zfill(2) for part in episode.groups())
        return settings.series / f"{show} S{season}E{number}{extension}"

    resolution = RESOLUTION.search(name)
    title = title_case(name[:resolution.start()]) if resolution else ""
    if not title:  # no resolution, or nothing in front of it
        return settings.other / f"{title_case(name)}{extension}"
    return settings.other / f"{title} ({resolution[1]}p){extension}"


def find_videos(folder: Path) -> list[Path]:
    return sorted(
        path for path in folder.iterdir()
        if path.suffix.lower() in VIDEO_EXTENSIONS and not path.name.startswith(".") and path.is_file()
    )


def transfer(source: Path, target: Path) -> None:
    """Renames a file. On its way to another drive it has a hidden name, so nothing ever finds half a video."""
    try:
        source.rename(target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        before = source.stat()
        partial = target.with_name(f".{target.name}.partial")
        shutil.copy2(source, partial)
        after = source.stat()
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns) or partial.stat().st_size != after.st_size:
            partial.unlink()
            raise OSError("it changed while it was copied") from None
        partial.rename(target)
        source.unlink()


def move(source: Path, target: Path, dry_run: bool) -> bool:
    """Moves a file without ever replacing an existing one."""
    if target.exists():
        log.debug(f"Skipping {source.name}, {target} already exists")
        return False
    log.info(f"{'Would move' if dry_run else 'Moving'} {source.name} to {target}")
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        transfer(source, target)
    return True


def group_series(folder: Path, dry_run: bool) -> int:
    """Moves episodes into a folder per series once there are several, or if the folder exists.

    Returns how many had to be skipped."""
    series = defaultdict(list)
    for file in find_videos(folder):
        if match := RENAMED_EPISODE.match(file.stem):
            series[match[1]].append(file)

    return sum(
        not move(file, folder / name / file.name, dry_run)
        for name, files in series.items() if len(files) > 1 or (folder / name).is_dir()
        for file in files
    )


def main(settings: Settings, dry_run: bool) -> str:
    if not settings.inbox.is_dir():
        raise JobError(f"{settings.inbox} is not available")

    moved = skipped = failed = 0
    for file in find_videos(settings.inbox):
        try:
            if time.time() - file.stat().st_mtime < settings.min_age_seconds:
                continue
            if move(file, new_path(file, settings), dry_run):
                moved += 1
            else:
                skipped += 1
        except OSError as error:
            log.error(f"Could not move {file.name}: {error}")
            failed += 1

    if settings.series.is_dir():
        skipped += group_series(settings.series, dry_run)
    if failed:
        raise JobError(f"{failed} files could not be moved")
    return f"{moved} files moved, {skipped} skipped"


if __name__ == "__main__":
    sys.exit(run(__file__, Settings, main))
