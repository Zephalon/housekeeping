from unittest import mock

from common import JobError
from local_inbox import Settings, main
from tests.helpers import JobTestCase


class LocalInboxTest(JobTestCase):
    def setUp(self):
        super().setUp()
        self.settings = Settings(*(self.folder / name for name in ("inbox", "nas/series", "nas/other")))
        for folder in (self.settings.inbox, self.settings.series, self.settings.other):
            folder.mkdir(parents=True)

    def test_sorts_like_the_other_inbox(self):
        for name in ("show.s01e01.mkv", "show.s01e02.mkv", "movie.720p.mp4"):
            self.create(f"inbox/{name}")
        self.assertEqual(main(self.settings, dry_run=False), "3 files moved, 0 skipped")
        self.assertEqual(self.files(), [
            "nas/other/Movie (720p).mp4", "nas/series/Show/Show S01E01.mkv", "nas/series/Show/Show S01E02.mkv",
        ])

    def test_nas_is_not_touched_without_a_finished_video(self):
        self.create("inbox/notes.txt")
        self.create("inbox/copying.mkv", age=0)
        self.create("inbox/_duplicates/movie.mkv")
        with mock.patch("file_rename.main") as sort:
            self.assertEqual(main(self.settings, dry_run=False), "0 files moved, 0 skipped")
        sort.assert_not_called()

    def test_duplicates_leave_the_inbox(self):
        self.create("inbox/movie.mkv", b"new")
        existing = self.create("nas/other/Movie.mkv", b"old")
        main(self.settings, dry_run=True)
        self.assertEqual(self.files("inbox"), ["movie.mkv"])
        self.assertEqual(main(self.settings, dry_run=False), "0 files moved, 1 skipped")
        self.assertEqual(self.files("inbox"), ["_duplicates/movie.mkv"])
        self.assertEqual(existing.read_bytes(), b"old")

    def test_missing_nas(self):
        self.create("inbox/movie.mkv")
        self.settings.other.rmdir()
        with self.assertRaises(JobError):
            main(self.settings, dry_run=False)
        self.assertEqual(self.files(), ["inbox/movie.mkv"])
