from collections import namedtuple
from pathlib import Path
from unittest import mock

from common import JobError
from drive_manager import DAY, GIB, File, Settings, main, select_files
from tests.helpers import JobTestCase

Usage = namedtuple("Usage", "total used free")


class SelectFilesTest(JobTestCase):
    FILES = [File(Path(name), 10, age * DAY) for name, age in (("a", 100), ("b", 50), ("c", 20), ("d", 1))]

    def select(self, bytes_to_free, max_age_days=0):
        return "".join(file.path.name for file in select_files(self.FILES, bytes_to_free, max_age_days))

    def test_deletes_only_as_much_as_needed(self):
        self.assertEqual(self.select(-5), "")
        self.assertEqual(self.select(0), "")
        self.assertEqual(self.select(1), "a")
        self.assertEqual(self.select(11), "ab")
        self.assertEqual(self.select(1000), "abcd")

    def test_expired_files_count_towards_the_space(self):
        self.assertEqual(self.select(-5, max_age_days=30), "ab")
        self.assertEqual(self.select(20, max_age_days=30), "ab")
        self.assertEqual(self.select(21, max_age_days=30), "abc")


class MainTest(JobTestCase):
    def setUp(self):
        super().setUp()
        for name, age in (("video/old.mp4", 9), ("video/new.mp4", 5), ("video/.hidden", 9), ("video/sub/deep.mp4", 9)):
            self.create(name, age=age * DAY)
        self.create("video/copying.mp4", age=0)

    def run_job(self, free_gib, dry_run=False, mounted=True, **settings):
        settings = {"drive": self.folder, "folder": self.folder / "video", "required_free_gib": 300, **settings}
        with mock.patch.object(Path, "is_mount", return_value=mounted), \
                mock.patch("shutil.disk_usage", return_value=Usage(1000 * GIB, 0, free_gib * GIB)):
            return main(Settings(**settings), dry_run)

    def test_enough_space(self):
        self.run_job(free_gib=400)
        self.assertEqual(len(self.files("video")), 5)

    def test_too_little_space_deletes_only_eligible_files(self):
        with self.assertRaisesRegex(JobError, "nothing left to delete"):
            self.run_job(free_gib=200)
        self.assertEqual(self.files("video"), [".hidden", "copying.mp4", "sub/deep.mp4"])

    def test_max_age_and_recursive(self):
        self.run_job(free_gib=400, max_age_days=7, recursive=True)
        self.assertEqual(self.files("video"), [".hidden", "copying.mp4", "new.mp4"])

    def test_dry_run_deletes_nothing(self):
        self.run_job(free_gib=400, max_age_days=1, dry_run=True)
        self.assertEqual(len(self.files("video")), 5)

    def test_unsafe_settings_delete_nothing(self):
        for settings in ({"mounted": False}, {"folder": Path("/")}, {"required_free_gib": 1000}):
            with self.subTest(settings), self.assertRaises(JobError):
                self.run_job(free_gib=0, **settings)
        self.assertEqual(len(self.files("video")), 5)
