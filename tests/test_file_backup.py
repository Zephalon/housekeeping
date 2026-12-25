import tarfile
from dataclasses import replace
from datetime import date
from unittest import mock

from common import JobError
from file_backup import Settings, main
from tests.helpers import JobTestCase


class FileBackupTest(JobTestCase):
    def setUp(self):
        super().setUp()
        sources = [self.create("app/settings.yaml", b"a: 1"), self.create("app/data/devices.db", b"devices").parent]
        self.settings = Settings("app", sources, self.folder / "nas", keep=3)
        self.settings.target.mkdir()
        self.today = f"app-{date.today():%Y%m%d}.tar.gz"

    def test_restores_files_and_folders(self):
        self.assertIn(self.today, main(self.settings, dry_run=False))
        with tarfile.open(self.settings.target / self.today) as archive:
            archive.extractall(self.folder / "restored", filter="data")
        restored = self.folder / "restored" / self.folder.relative_to("/") / "app"
        self.assertEqual((restored / "settings.yaml").read_bytes(), b"a: 1")
        self.assertEqual((restored / "data/devices.db").read_bytes(), b"devices")

    def test_dry_run_writes_nothing(self):
        main(self.settings, dry_run=True)
        self.assertEqual(self.files("nas"), [])

    def test_keeps_the_newest_archives_and_foreign_files(self):
        for name in ("app-20260101.tar.gz", "app-20260102.tar.gz", "app-20260103.tar.gz", "app-notes.tar.gz", "other-20250101.tar.gz"):
            self.create(f"nas/{name}")
        for _ in range(2):  # the second run of a day replaces the first one
            main(self.settings, dry_run=False)
        self.assertEqual(self.files("nas"), [
            "app-20260102.tar.gz", "app-20260103.tar.gz", self.today, "app-notes.tar.gz", "other-20250101.tar.gz",
        ])

    def test_failure_keeps_the_old_archives(self):
        self.create(f"nas/{self.today}", b"old")
        missing = replace(self.settings, sources=[*self.settings.sources, self.folder / "missing"])
        with self.assertRaises(OSError):
            main(missing, dry_run=False)
        with mock.patch("pathlib.Path.read_bytes", return_value=b"damaged"), self.assertRaises(JobError):
            main(self.settings, dry_run=False)
        self.assertEqual(self.files("nas"), [self.today])
        self.assertEqual((self.settings.target / self.today).read_bytes(), b"old")

    def test_missing_nas(self):
        with self.assertRaises(JobError):
            main(replace(self.settings, target=self.folder / "gone"), dry_run=False)
        self.assertFalse((self.folder / "gone").exists())

    def test_never_deletes_everything(self):
        with self.assertRaises(JobError):
            main(replace(self.settings, keep=0), dry_run=False)
