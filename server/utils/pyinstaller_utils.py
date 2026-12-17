"""Support for running as a PyInstaller bundle.

A onefile bundle unpacks into a temporary ``_MEIxxxx`` directory which is deleted
when the process exits, so nothing that needs to survive may be written there.
"""

import logging
import os
import re
import sys


APP_NAME = "DigiScript"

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
    if not is_frozen():
        return False

    # Catches anything logged before the server configures its own handlers
    logging.basicConfig(
        filename=os.path.join(get_log_dir(), "digiscript.log"),
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logging.info(f"Running as PyInstaller bundle from {getattr(sys, '_MEIPASS')}")
    return True
