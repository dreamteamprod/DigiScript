import contextlib
import json
import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

from digi_server.settings import Settings
from test.conftest import DigiScriptTestCase


class TestLoggingSettingDefaults(DigiScriptTestCase):
    def test_log_level_defaults_to_info(self):
        self.assertEqual("INFO", self._app.digi_settings.settings["log_level"].default)

    def test_log_redaction_enabled_by_default(self):
        setting = self._app.digi_settings.settings["log_redaction"]
        self.assertTrue(setting.default)
        self.assertTrue(setting.get_value())


class TestSavedLoggingSettingsAreKept(DigiScriptTestCase):
    """A value already saved in the settings file wins over a changed default."""

    def get_app(self):
        with open(self.settings_path, encoding="UTF-8") as file_pointer:
            saved = json.load(file_pointer)
        saved["log_redaction"] = False
        saved["log_level"] = "DEBUG"
        with open(self.settings_path, "w", encoding="UTF-8") as file_pointer:
            json.dump(saved, file_pointer)
        return super().get_app()

    def test_saved_log_redaction_is_not_overridden(self):
        setting = self._app.digi_settings.settings["log_redaction"]
        self.assertFalse(setting.get_value())

    def test_saved_log_level_is_not_overridden(self):
        setting = self._app.digi_settings.settings["log_level"]
        self.assertEqual("DEBUG", setting.get_value())


class TestUnknownSettingsAreDroppedOnLoad(DigiScriptTestCase):
    """A key in the settings file with no matching defined setting (e.g. left over
    from a removed setting such as the old ``default_ui``) is logged and dropped
    from the file on the very next load, rather than lingering forever."""

    def get_app(self):
        with open(self.settings_path, encoding="UTF-8") as file_pointer:
            saved = json.load(file_pointer)
        saved["some_removed_setting"] = "old"
        with open(self.settings_path, "w", encoding="UTF-8") as file_pointer:
            json.dump(saved, file_pointer)
        return super().get_app()

    def test_unknown_key_is_removed_from_the_file(self):
        with open(self.settings_path, encoding="UTF-8") as file_pointer:
            saved = json.load(file_pointer)
        self.assertNotIn("some_removed_setting", saved)


class TestBundledInstallPaths(DigiScriptTestCase):
    """In a PyInstaller bundle, data must live outside the extraction directory."""

    PATH_SETTINGS = (
        "db_path",
        "log_path",
        "db_log_path",
        "client_log_path",
        "compiled_script_path",
        "draft_script_path",
    )

    def setUp(self):
        super().setUp()
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.home = os.path.join(temp_dir.name, "home")
        self.bundle_settings = os.path.join(temp_dir.name, "settings.json")
        patchers = (
            patch.object(sys, "frozen", True, create=True),
            patch.object(
                sys, "_MEIPASS", os.path.join(temp_dir.name, "_MEIab12cd"), create=True
            ),
            patch.dict(os.environ, {"HOME": self.home, "APPDATA": self.home}),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _load_settings(self):
        settings = Settings(MagicMock(), self.bundle_settings)
        self.addCleanup(settings._file_watcher.stop)
        return settings

    def _assert_paths_in_home(self, settings):
        for key in self.PATH_SETTINGS:
            with self.subTest(setting=key):
                value = settings.settings[key].get_value()
                self.assertIn(self.home, value)
                self.assertNotIn("_MEI", value)

    def test_default_paths_are_in_the_user_directory(self):
        self._assert_paths_in_home(self._load_settings())

    def test_saved_bundle_paths_are_reset(self):
        stale = os.path.join(os.sep, "tmp", "_MEIzz99zz", "conf", "draft_scripts")
        with open(self.bundle_settings, "w", encoding="UTF-8") as file_pointer:
            json.dump({"draft_script_path": stale}, file_pointer)

        self._assert_paths_in_home(self._load_settings())
        with open(self.bundle_settings, encoding="UTF-8") as file_pointer:
            self.assertNotIn("_MEI", json.load(file_pointer)["draft_script_path"])


class TestRelativeSettingsPath(DigiScriptTestCase):
    def test_bare_filename_is_made_absolute(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)

        with contextlib.chdir(temp_dir.name):
            settings = Settings(MagicMock(), "my.json")
            self.addCleanup(settings._file_watcher.stop)
            expected = os.path.join(os.getcwd(), "my.json")

        self.assertEqual(expected, settings.settings_path)
        self.assertTrue(os.path.isfile(expected))
