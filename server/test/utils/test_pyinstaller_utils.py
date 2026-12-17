import logging
import os
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from utils.pyinstaller_utils import (
    configure_for_pyinstaller,
    is_stale_bundle_path,
    remove_startup_log_handler,
)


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


class TestStartupLogHandler(TestCase):
    def test_handler_is_attached_for_start_up_then_removed(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root_logger = logging.getLogger()
        self.addCleanup(root_logger.setLevel, root_logger.level)
        self.addCleanup(remove_startup_log_handler)
        before = list(root_logger.handlers)

        home = {"HOME": temp_dir.name, "APPDATA": temp_dir.name}
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "_MEIPASS", temp_dir.name, create=True),
            patch.dict(os.environ, home),
        ):
            configure_for_pyinstaller()

        self.assertEqual(len(before) + 1, len(root_logger.handlers))
        remove_startup_log_handler()
        self.assertEqual(before, root_logger.handlers)
