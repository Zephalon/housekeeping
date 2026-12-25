import errno
import shutil
from pathlib import Path
from unittest import mock

from common import JobError
from file_rename import Settings, main, new_path
from tests.helpers import JobTestCase


class FileRenameTest(JobTestCase):
    def setUp(self):
        super().setUp()
        self.settings = Settings(*(self.folder / name for name in ("inbox", "series", "other")))
        for folder in (self.settings.inbox, self.settings.series, self.settings.other):
            folder.mkdir()

    def test_names(self):
        for old, new in {
            "Watch.some_show.s1e2.1080p.WEB.MKV": "series/Some Show S01E02.mkv",
            "Night.Watch.S01E01.mkv": "series/Night Watch S01E01.mkv",
            "long+runner - S12E104.mp4": "series/Long Runner S12E104.mp4",
            "don't.look.s01e01.mp4": "series/Don't Look S01E01.mp4",
            "S01E01.mkv": "series/Unknown Series S01E01.mkv",
            "some.movie.2019.1080p.x264.mkv": "other/Some Movie 2019 (1080p).mkv",
            "the_2nd_movie.mp4": "other/The 2nd Movie.mp4",
            "gravity.3d.o'brien.mkv": "other/Gravity 3D O'Brien.mkv",
            "1080p.mkv": "other/1080P.mkv",
        }.items():
            with self.subTest(old):
                self.assertEqual(new_path(Path(old), self.settings), self.folder / new)

    def test_moves_and_groups(self):
        for name in ("show.s01e01.mkv", "show.s01e02.mkv", "single.s01e01.mkv", "movie.720p.mp4", "notes.txt", ".a.mkv"):
            self.create(f"inbox/{name}")
        self.create("inbox/copying.mkv", age=0)
        main(self.settings, dry_run=False)
        self.assertEqual(self.files(), [
            "inbox/.a.mkv", "inbox/copying.mkv", "inbox/notes.txt", "other/Movie (720p).mp4",
            "series/Show/Show S01E01.mkv", "series/Show/Show S01E02.mkv", "series/Single S01E01.mkv",
        ])

    def test_another_drive(self):
        rename = Path.rename

        def rename_on_one_drive(source, target):
            if source.parent != target.parent:
                raise OSError(errno.EXDEV, "other drive")
            return rename(source, target)

        self.create("inbox/movie.mkv", b"video")
        with mock.patch.object(Path, "rename", rename_on_one_drive):
            main(self.settings, dry_run=False)
            self.assertEqual(self.files(), ["other/Movie.mkv"])
            self.assertEqual((self.settings.other / "Movie.mkv").read_bytes(), b"video")

            # A video that is still growing stays where it is
            growing = self.create("inbox/growing.mkv")
            copy = shutil.copy2
            with mock.patch("shutil.copy2", lambda source, target: (copy(source, target), growing.write_bytes(b"more"))):
                with self.assertRaises(JobError):
                    main(self.settings, dry_run=False)
        self.assertEqual(self.files(), ["inbox/growing.mkv", "other/Movie.mkv"])

    def test_never_replaces_files(self):
        self.create("inbox/movie.mkv", b"new")
        existing = self.create("other/Movie.mkv", b"old")
        self.assertEqual(main(self.settings, dry_run=False), "0 files moved, 1 skipped")
        self.assertEqual(existing.read_bytes(), b"old")
        self.assertEqual(self.files("inbox"), ["movie.mkv"])

    def test_duplicate_episodes_are_counted(self):
        self.create("series/Show S01E01.mkv")
        self.create("series/Show/Show S01E01.mkv")
        self.assertEqual(main(self.settings, dry_run=False), "0 files moved, 1 skipped")
        self.assertEqual(self.files(), ["series/Show S01E01.mkv", "series/Show/Show S01E01.mkv"])

    def test_dry_run_moves_nothing(self):
        self.create("inbox/movie.mkv")
        self.assertEqual(main(self.settings, dry_run=True), "1 files moved, 0 skipped")
        self.assertEqual(self.files(), ["inbox/movie.mkv"])

    def test_missing_folders(self):
        self.settings.series.rmdir()
        self.assertEqual(main(self.settings, dry_run=False), "0 files moved, 0 skipped")
        self.settings.inbox.rmdir()
        with self.assertRaises(JobError):
            main(self.settings, dry_run=False)
