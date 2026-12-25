import fcntl
import json
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import common
import drive_manager
import file_rename
import health_check
import local_inbox
import video_cleanup
from tests.helpers import JobTestCase


@dataclass(frozen=True)
class Settings:
    folder: Path
    limit: int = 1


class CommonTest(JobTestCase):
    def setUp(self):
        super().setUp()
        state = mock.patch.object(common, "STATE_DIR", self.folder / "state")
        state.start()
        self.addCleanup(state.stop)
        self.script = self.create("job.py")
        self.config = self.create("config.toml", b'[job]\nfolder = "/data"\n')

    def run_job(self, task, *arguments):
        task.__module__ = __name__
        return common.run(str(self.script), Settings, task, ["--config", str(self.config), *arguments])

    def status(self):
        return json.loads((self.folder / "state/job.status.json").read_text())

    def test_example_config_fits_all_jobs(self):
        example = common.BASE_DIR / "config.example.toml"
        for job in (drive_manager, file_rename, health_check, local_inbox, video_cleanup):
            settings = common.load_settings(example, job.__name__, job.Settings)
            self.assertIsInstance(settings, job.Settings)
        self.assertIsInstance(settings.folders[0], Path)

    def test_config_mistakes_are_reported(self):
        for content in (b"[job]\nfolder = 1 2", b"[other]", b"[job]\nlimit = 2", b'[job]\nfolder = "/"\nlimt = 2'):
            with self.subTest(content), self.assertRaises(common.JobError):
                common.load_settings(self.create("config.toml", content), "job", Settings)
        with self.assertRaises(common.JobError):
            common.load_settings(self.folder / "missing.toml", "job", Settings)

    def test_success_and_failure_end_up_in_the_status(self):
        self.assertEqual(self.run_job(lambda settings, dry_run: f"checked {settings.folder}"), 0)
        self.assertEqual((self.status()["state"], self.status()["message"]), ("ok", "checked /data"))

        for error in (common.JobError("not mounted"), OSError("not mounted"), ValueError("not mounted")):
            with self.subTest(error):
                self.assertEqual(self.run_job(mock.Mock(side_effect=error)), 1)
                self.assertEqual((self.status()["state"], self.status()["message"]), ("failed", "not mounted"))

    def test_dry_run_writes_no_status(self):
        self.assertEqual(self.run_job(lambda settings, dry_run: str(dry_run), "--dry-run"), 0)
        self.assertFalse((self.folder / "state").exists())

    def test_second_start_is_skipped(self):
        task = mock.Mock()
        with open(self.script) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.run_job(task), 0)
        task.assert_not_called()

    def test_jobs_can_share_a_lock(self):
        task = mock.Mock()
        other = self.create("other_job.py")
        with open(other) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(common.run(str(self.script), Settings, task, ["--config", str(self.config)], lock=str(other)), 0)
        task.assert_not_called()
