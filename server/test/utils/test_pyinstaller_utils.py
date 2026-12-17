import os
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from utils.pyinstaller_utils import is_stale_bundle_path


class TestIsStaleBundlePath(TestCase):
    def setUp(self):
        for name, value in (("frozen", True), ("_MEIPASS", tempfile.gettempdir())):
            patcher = patch.object(sys, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_unix_and_windows_bundle_paths_are_stale(self):
        for value in (
            "/tmp/_MEI000122d4wAfNpv/digi_server/../conf/draft_scripts",
            r"C:\Users\a\AppData\Local\Temp\_MEI123452\conf\compiled_scripts",
            "sqlite:////tmp/_MEIab12cd/conf/digiscript.sqlite",
        ):
            with self.subTest(value=value):
                self.assertTrue(is_stale_bundle_path(value))

    def test_other_values_are_not_stale(self):
        for value in (
            os.path.join("home", "a", "DigiScript", "conf"),
            "/srv/_MEI/conf",
            "/srv/my_MEIdata123/conf",
            None,
            5,
        ):
            with self.subTest(value=value):
                self.assertFalse(is_stale_bundle_path(value))

    def test_nothing_is_stale_when_running_from_source(self):
        with patch.object(sys, "frozen", False):
            self.assertFalse(is_stale_bundle_path("/tmp/_MEIab12cd/conf"))
