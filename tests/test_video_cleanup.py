import shutil
import subprocess
import unittest
from unittest import mock

import common
from common import JobError
from tests.helpers import JobTestCase
from video_cleanup import Settings, load_cache, main

CREATE_VIDEO = "ffmpeg -v error -f lavfi -i testsrc=duration=1:size=64x64:rate=5 -c:v mpeg4 -f matroska -"


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
class VideoCleanupTest(JobTestCase):
    @classmethod
    def setUpClass(cls):
        cls.video = subprocess.run(CREATE_VIDEO.split(), stdout=subprocess.PIPE, check=True).stdout

    def setUp(self):
        super().setUp()
        state = mock.patch.object(common, "STATE_DIR", self.folder / "state")
        state.start()
        self.addCleanup(state.stop)
        self.create("library/show/good.mkv", self.video)

    def run_job(self, dry_run=False, **settings):
        return main(Settings(**{
            "folders": [self.folder / "library"], "quarantine": self.folder / "library/_quarantine",
            "retry_delay_seconds": 0, "report": self.folder / "report.txt", **settings,
        }), dry_run)

    def cached(self):
        return [path.rsplit("/", 1)[1] for path in load_cache(self.folder / "state/video_cleanup.cache.json")]

    def test_broken_files_are_quarantined_and_good_ones_remembered(self):
        self.create("library/a/broken.mp4", b"no video")
        self.create("library/b/broken.mp4", b"")
        self.assertEqual(self.run_job(), "3 videos checked, 2 broken, 0 unclear")
        self.assertEqual(len(self.files("library/_quarantine")), 2)
        self.assertEqual(self.cached(), ["good.mkv"])
        self.assertEqual((self.folder / "report.txt").read_text().count("BROKEN"), 2)
        self.assertEqual(self.run_job(), "0 videos checked, 0 broken, 0 unclear")

    def test_changed_files_are_checked_again(self):
        self.run_job()
        self.create("library/show/good.mkv", self.video, age=60)
        self.assertEqual(self.run_job(), "1 videos checked, 0 broken, 0 unclear")

    def test_deleted_files_are_forgotten(self):
        self.run_job()
        (self.folder / "library/show/good.mkv").unlink()
        self.run_job()
        self.assertEqual(self.cached(), [])

    def test_unreadable_files_stay_and_stop_the_run(self):
        for number in range(5):
            self.create(f"library/{number}.mp4", b"no video")
        with mock.patch("video_cleanup.is_readable", return_value=False), self.assertRaisesRegex(JobError, "3 access"):
            self.run_job()
        self.assertEqual(len(self.files("library")), 6)
        self.assertEqual((self.folder / "report.txt").read_text().count("UNCLEAR"), 3)

    def test_missing_folder_is_skipped_but_not_forgotten(self):
        self.create("second/other.mkv", self.video)
        folders = [self.folder / "library", self.folder / "second"]
        self.run_job(folders=folders)
        (self.folder / "library").rename(self.folder / "gone")
        self.assertEqual(self.run_job(folders=folders), "0 videos checked, 0 broken, 0 unclear")
        self.assertEqual(sorted(self.cached()), ["good.mkv", "other.mkv"])
        with self.assertRaises(JobError):
            self.run_job()
        self.assertEqual(len(self.cached()), 2)

    def test_dry_run_and_report_only_move_nothing(self):
        self.create("library/broken.mp4", b"no video")
        for settings in ({"dry_run": True}, {"move_broken": False}):
            with self.subTest(settings):
                self.assertEqual(self.run_job(**settings), "2 videos checked, 1 broken, 0 unclear")
                self.assertEqual(self.files("library"), ["broken.mp4", "show/good.mkv"])

    def test_full_scan_finds_damage_that_the_quick_check_misses(self):
        middle = len(self.video) // 2
        self.create("library/damaged.mkv", self.video[:middle] + b"\0" * 600 + self.video[middle + 600:])
        self.create("library/incomplete.mkv", self.video[:middle])
        self.assertEqual(self.run_job(dry_run=True), "3 videos checked, 0 broken, 0 unclear")
        self.assertEqual(self.run_job(dry_run=True, full_scan=True), "3 videos checked, 2 broken, 0 unclear")
