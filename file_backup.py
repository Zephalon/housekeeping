"""Packs single files and folders into one small archive per day on the NAS.

For data that changes often and has to be restored quickly, without unpacking the image of backup.sh."""

import io
import sys
import tarfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from common import JobError, log, run


@dataclass(frozen=True)
class Settings:
    name: str            # beginning of the archive name
    sources: list[Path]  # files and folders
    target: Path         # folder on the NAS, has to exist
    keep: int = 14       # number of archives


def pack(sources: list[Path]) -> bytes:
    """The archive keeps the full paths, so "tar -xzf <archive> -C /" puts everything back in its place."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for source in sources:
            archive.add(source)
    return buffer.getvalue()


def main(settings: Settings, dry_run: bool) -> str:
    if settings.keep < 1:
        raise JobError("keep has to be at least 1")
    # Without the NAS the archive would end up below its empty mount point, on the disk it is meant to protect
    if not settings.target.is_dir():
        raise JobError(f"{settings.target} is not available")

    data = pack(settings.sources)
    archive = settings.target / f"{settings.name}-{date.today():%Y%m%d}.tar.gz"
    message = f"{len(settings.sources)} sources in {archive.name}, {len(data) / 1024:.0f} KiB"
    if dry_run:
        return message

    # The archive only gets its name once it has arrived completely. An older one of the same day is replaced
    partial = archive.with_name(f"{archive.name}.partial")
    try:
        partial.write_bytes(data)
        if partial.read_bytes() != data:
            raise JobError(f"{archive.name} is damaged on the NAS")
        partial.replace(archive)
    finally:
        partial.unlink(missing_ok=True)

    # The date in the name sorts the archives by age
    for old in sorted(settings.target.glob(f"{settings.name}-{'[0-9]' * 8}.tar.gz"))[:-settings.keep]:
        log.info(f"Deleting {old.name}")
        old.unlink()
    return message


if __name__ == "__main__":
    sys.exit(run(__file__, Settings, main))
