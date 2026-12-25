"""Reports jobs that failed or did not run, and drives that are full or missing."""

import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

from common import JobError, log, read_status, run


@dataclass(frozen=True)
class Settings:
    max_age_hours: dict[str, float]  # job: hours since the last run
    min_free_percent: dict[str, float]  # mount point: free space
    notify: list[str] = field(default_factory=list)  # command that gets the message as its last argument


# The messages contain no changing numbers, otherwise every run would send a new notification
def check_job(job: str, max_age_hours: float) -> str | None:
    status = read_status(job)
    if status is None:
        return f"{job} has never run"
    if time.time() - status["time"] > max_age_hours * 60 * 60:
        return f"{job} has not run for more than {max_age_hours:g} hours"
    if status["state"] != "ok":
        return f"{job} failed: {status['message']}"
    return None


def check_drive(drive: str, min_free_percent: float) -> str | None:
    try:
        usage = shutil.disk_usage(drive)
    except OSError as error:
        return f"{drive} is not available: {error.strerror}"
    # An automount point without its drive has no size
    if not usage.total:
        return f"{drive} is not mounted"
    if usage.free / usage.total * 100 < min_free_percent:
        return f"{drive} has less than {min_free_percent:g} % free space"
    return None


def main(settings: Settings, dry_run: bool) -> str:
    results = [check_job(*item) for item in settings.max_age_hours.items()]
    results += [check_drive(*item) for item in settings.min_free_percent.items()]
    problems = [result for result in results if result]
    message = "; ".join(problems) or "Everything is fine"

    # Only changes are worth a notification, and a first run without problems is none
    previous = read_status("health_check") or {"message": "Everything is fine"}
    if settings.notify and not dry_run and message != previous["message"]:
        try:
            subprocess.run([*settings.notify, message], check=True, timeout=60, stdout=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            log.error(f"Could not send the notification: {error}")
            problems.append("notification failed")  # differs from the next message, so that run tries again

    if problems:
        raise JobError("; ".join(problems))
    return message


if __name__ == "__main__":
    sys.exit(run(__file__, Settings, main))
