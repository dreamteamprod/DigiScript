"""Support for running as a PyInstaller bundle.

A onefile bundle unpacks into a temporary ``_MEIxxxx`` directory which is deleted
when the process exits, so nothing that needs to survive may be written there.
"""

import logging
import os
import re
import sys


APP_NAME = "DigiScript"

# Log handler covering start-up, until the server attaches its own
_startup_handler = None

# A PyInstaller extraction directory appearing anywhere within a path
_BUNDLE_DIR_PATTERN = re.compile(r"[\\/]_MEI[A-Za-z0-9]{4,}[\\/]")


def is_frozen() -> bool:
    """:returns: ``True`` if running in a PyInstaller bundle."""
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def get_resource_path(relative_path: str) -> str:
    """Get the absolute path to a read-only resource shipped with the application.

    :param relative_path: Path relative to the application root.
    :returns: The absolute path, inside the bundle when frozen.
    """
    if is_frozen():
        base_path = getattr(sys, "_MEIPASS")
    else:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def _get_user_data_dir(name: str) -> str:
    """Get (and create) a per-user directory which outlives the bundle.

    :param name: Subdirectory of the application's data directory.
    :returns: The absolute directory path.
    """
    if sys.platform == "win32":
        base_dir = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base_dir = os.path.expanduser("~/Library/Application Support")
    else:
        base_dir = os.path.expanduser("~/.config")
    path = os.path.join(base_dir, APP_NAME, name)
    os.makedirs(path, exist_ok=True)
    return path


def get_conf_dir() -> str:
    """:returns: Directory for configuration and data in a bundled install."""
    return _get_user_data_dir("conf")


def get_log_dir() -> str:
    """:returns: Directory for log files in a bundled install."""
    return _get_user_data_dir("logs")


def is_stale_bundle_path(value) -> bool:
    """Whether a stored setting points into a bundle extraction directory.

    Older binaries saved such paths to the settings file. They refer to a
    directory which no longer exists, or which the OS may clear at any time.

    :param value: A setting value of any type.
    :returns: ``True`` only when frozen and the value is such a path.
    """
    return (
        is_frozen()
        and isinstance(value, str)
        and _BUNDLE_DIR_PATTERN.search(value) is not None
    )


def configure_for_pyinstaller() -> bool:
    """Apply start-up configuration needed by a bundled install.

    :returns: ``True`` if running in a PyInstaller bundle.
    """
    global _startup_handler  # noqa: PLW0603
    if not is_frozen():
        return False

    # A bundle may have no usable console, so record start-up (and any crash
    # during it) in the log file
    _startup_handler = logging.FileHandler(
        os.path.join(get_log_dir(), "digiscript.log"), encoding="utf-8"
    )
    _startup_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    root_logger = logging.getLogger()
    root_logger.addHandler(_startup_handler)
    root_logger.setLevel(logging.INFO)
    logging.info(f"Running as PyInstaller bundle from {getattr(sys, '_MEIPASS')}")
    return True


def remove_startup_log_handler() -> None:
    """Detach the start-up log handler, once the server has its own.

    Left in place it would write every record to the log a second time, and hold
    the file open against rotation.
    """
    global _startup_handler  # noqa: PLW0603
    if _startup_handler is not None:
        logging.getLogger().removeHandler(_startup_handler)
        _startup_handler.close()
        _startup_handler = None
