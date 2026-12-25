import json
import sys
import time
from collections import namedtuple
from unittest import mock

import common
from common import JobError
from health_check import Settings, main
from tests.helpers import JobTestCase

Usage = namedtuple("Usage", "total used free")
# Appends the message to the file given as first argument
NOTIFY = [sys.executable, "-c", "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')"]


class HealthCheckTest(JobTestCase):
    def setUp(self):
        super().setUp()
        state = mock.patch.object(common, "STATE_DIR", self.folder)
        state.start()
        self.addCleanup(state.stop)
        self.write_status("backup")

    def write_status(self, job, state="ok", message="", hours_ago=1):
        status = {"state": state, "time": int(time.time() - hours_ago * 3600), "message": message}
        (self.folder / f"{job}.status.json").write_text(json.dumps(status))

    def run_job(self, free=50, notify=(), dry_run=False):
        with mock.patch("shutil.disk_usage", return_value=Usage(100, 100 - free, free)):
            return main(Settings({"backup": 24}, {"/": 10}, list(notify)), dry_run)

    def test_no_problems(self):
        self.assertEqual(self.run_job(), "Everything is fine")

    def test_problems_with_jobs(self):
        for status, message in (
            ({"state": "failed", "message": "NAS not mounted"}, "backup failed: NAS not mounted"),
            ({"hours_ago": 25}, "backup has not run for more than 24 hours"),
        ):
            self.write_status("backup", **status)
            with self.subTest(message), self.assertRaisesRegex(JobError, message):
                self.run_job()
        (self.folder / "backup.status.json").unlink()
        with self.assertRaisesRegex(JobError, "backup has never run"):
            self.run_job()

    def test_problems_with_drives(self):
        with self.assertRaisesRegex(JobError, "/ has less than 10 % free space"):
            self.run_job(free=9)
        for usage, message in ((mock.Mock(side_effect=OSError(112, "Host is down")), "Host is down"),
                               (mock.Mock(return_value=Usage(0, 0, 0)), "not mounted")):
            with self.subTest(message), mock.patch("shutil.disk_usage", usage), self.assertRaisesRegex(JobError, message):
                main(Settings({}, {"/media/nas": 5}), False)

    def test_notifies_only_about_changes(self):
        inbox = self.folder / "messages"
        notify = [*NOTIFY, str(inbox)]

        def check(free, dry_run=False):
            try:
                state, message = "ok", self.run_job(free, notify, dry_run)
            except JobError as error:
                state, message = "failed", str(error)
            if not dry_run:
                self.write_status("health_check", state, message)

        check(50)
        check(5, dry_run=True)
        self.assertFalse(inbox.exists())
        for free in (5, 4, 50, 50):
            check(free)
        self.assertEqual(inbox.read_text().splitlines(), ["/ has less than 10 % free space", "Everything is fine"])

    def test_failed_notification_is_a_problem(self):
        with self.assertRaisesRegex(JobError, "less than 10 % free space; notification failed"):
            self.run_job(free=5, notify=["/does/not/exist"])
