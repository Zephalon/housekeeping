"""Checks new and changed videos with FFmpeg and moves broken ones to a quarantine folder."""

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

import common
from common import JobError, log, run

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".m4v"}
READ_TEST_BYTES = 64 * 1024
SAVE_INTERVAL = 25  # save the cache after this many videos


@dataclass(frozen=True)
class Settings:
    folders: list[Path]
    quarantine: Path
    move_broken: bool = True  # False = only report broken files
    full_scan: bool = False  # True = decode the whole video, very slow over the network
    min_age_seconds: float = 20  # skip files that are still being copied
    attempts: int = 2  # a file is only broken if every attempt says so
    retry_delay_seconds: float = 5
    max_access_errors: int = 3  # stop after this many in a row, the NAS is probably down
    report: Path = common.STATE_DIR / "video_cleanup.report.txt"  # lists everything that was found


class Result(Enum):
    OK = auto()
    BROKEN = auto()
    UNCLEAR = auto()  # not readable right now: never moved, checked again on the next run


def fingerprint(path: Path) -> dict:
    stat = path.stat()
    return {"mtime": stat.st_mtime, "size": stat.st_size}


def load_cache(file: Path) -> dict:
    """Returns the fingerprints of all videos that passed the check."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_cache(file: Path, cache: dict) -> None:
    file.parent.mkdir(exist_ok=True)
    temporary = file.with_suffix(".tmp")
    temporary.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    temporary.replace(file)


def find_videos(folder: Path, quarantine: Path) -> list[Path]:
    def stop(error: OSError) -> None:
        # os.walk() skips unreadable folders silently, which would look like deleted videos
        raise error

    videos = []
    for root, folders, files in os.walk(folder, onerror=stop):
        folders[:] = [
            name for name in folders
            if name != quarantine.name or Path(root, name).resolve() != quarantine.resolve()
        ]
        videos += [
            Path(root, name) for name in files
            if not name.startswith(".") and Path(name).suffix.lower() in VIDEO_EXTENSIONS
        ]
    return videos


def is_readable(video: Path) -> bool:
    """Reads the start and the end, to tell a broken file from a broken connection."""
    try:
        with open(video, "rb") as file:
            file.read(READ_TEST_BYTES)
            file.seek(max(0, video.stat().st_size - READ_TEST_BYTES))
            file.read(READ_TEST_BYTES)
        return True
    except OSError:
        return False


def check_once(video: Path, full_scan: bool) -> tuple[Result, str]:
    if full_scan:
        command, timeout = ["ffmpeg", "-v", "error", "-i", video, "-f", "null", "-"], 600
    else:
        command, timeout = ["ffprobe", "-v", "error", "-show_format", "-show_streams", video], 30

    try:
        if video.stat().st_size == 0:
            return Result.BROKEN, "file is empty"
        process = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return Result.UNCLEAR, f"no result after {timeout} seconds"
    except OSError as error:
        return Result.UNCLEAR, str(error)

    errors = process.stderr.strip().splitlines()
    # When decoding, FFmpeg reports damaged and incomplete videos but still exits with 0
    if process.returncode == 0 and not (full_scan and errors):
        return Result.OK, ""
    reason = errors[-1] if errors else "unknown FFmpeg error"
    # FFmpeg also fails if the NAS drops out, so only trust it if the file is readable
    return Result.BROKEN if is_readable(video) else Result.UNCLEAR, reason


def check(video: Path, settings: Settings) -> tuple[Result, str]:
    for attempt in range(settings.attempts):
        if attempt:
            time.sleep(settings.retry_delay_seconds)
        result, reason = check_once(video, settings.full_scan)
        if result is not Result.BROKEN:
            break
    return result, reason


def move_to_quarantine(video: Path, quarantine: Path) -> Path:
    quarantine.mkdir(parents=True, exist_ok=True)
    target = quarantine / video.name
    if target.exists():
        target = target.with_stem(f"{video.stem}_{time.strftime('%Y%m%d_%H%M%S')}")
    shutil.move(video, target)
    return target


def write_report(settings: Settings, line: str, dry_run: bool) -> None:
    log.warning(line)
    if dry_run:
        return
    with open(settings.report, "a", encoding="utf-8") as report:
        report.write(f"{time.strftime('%d.%m.%Y %H:%M:%S')} {line}\n")


def main(settings: Settings, dry_run: bool) -> str:
    tool = "ffmpeg" if settings.full_scan else "ffprobe"
    if not shutil.which(tool):
        raise JobError(f"{tool} is not installed")

    missing = [folder for folder in settings.folders if not folder.is_dir()]
    if len(missing) == len(settings.folders):
        raise JobError("none of the folders is available")
    for folder in missing:
        log.warning(f"{folder} is not available, skipping it")

    cache_file = common.STATE_DIR / "video_cleanup.cache.json"
    old_cache = load_cache(cache_file)
    # Videos in a missing folder are not gone, so remember them
    cache = {video: seen for video, seen in old_cache.items() if any(Path(video).is_relative_to(f) for f in missing)}
    pending = []
    videos = [
        video for folder in settings.folders if folder not in missing
        for video in find_videos(folder, settings.quarantine)
    ]
    for video in videos:
        try:
            current = fingerprint(video)
        except FileNotFoundError:
            continue  # moved or deleted in the meantime
        if old_cache.get(str(video)) == current:
            cache[str(video)] = current
        elif time.time() - current["mtime"] >= settings.min_age_seconds:
            pending.append((video, current))

    broken = unclear = errors_in_a_row = 0
    try:
        for count, (video, current) in enumerate(pending, start=1):
            result, reason = check(video, settings)
            errors_in_a_row = errors_in_a_row + 1 if result is Result.UNCLEAR else 0

            if result is Result.OK:
                cache[str(video)] = current
            elif result is Result.UNCLEAR:
                unclear += 1
                write_report(settings, f"UNCLEAR {video} | checked again on the next run | {reason}", dry_run)
                if errors_in_a_row >= settings.max_access_errors:
                    raise JobError(f"stopped after {errors_in_a_row} access errors in a row: {reason}")
            else:
                broken += 1
                outcome = "not moved"
                if settings.move_broken and not dry_run:
                    try:
                        outcome = f"moved to {move_to_quarantine(video, settings.quarantine)}"
                    except OSError as error:  # one stubborn file must not block all others
                        outcome = f"could not be moved: {error}"
                write_report(settings, f"BROKEN {video} | {outcome} | {reason}", dry_run)

            if count % SAVE_INTERVAL == 0:
                log.info(f"{count} of {len(pending)} checked")
                if not dry_run:
                    save_cache(cache_file, cache)
    finally:
        if not dry_run:
            save_cache(cache_file, cache)

    return f"{len(pending)} videos checked, {broken} broken, {unclear} unclear"


if __name__ == "__main__":
    sys.exit(run(__file__, Settings, main))
