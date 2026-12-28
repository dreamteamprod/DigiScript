#!/usr/bin/env python3
import asyncio
import logging
import os
import signal
import time

from tornado.options import define, options, parse_command_line

from digi_server.app_server import DigiScriptServer
from digi_server.logger import (
    add_logging_level,
    get_logger,
    install_exception_hooks,
)
from utils.pyinstaller_utils import configure_for_pyinstaller


IS_FROZEN = configure_for_pyinstaller()


add_logging_level("TRACE", logging.DEBUG - 5)
get_logger().setLevel(logging.DEBUG)

define(
    "debug",
    type=bool,
    default=False,
    help="Development mode: autoreload, relaxed WebSocket origin checks. "
    "Never enable on a deployed server.",
)
define("port", type=int, default=8080, help="port to listen on")
define("settings_path", type=str, default=None, help="Path to settings JSON file")
define("skip_migrations", type=bool, default=False, help="skip database migrations")


SHUTDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM)
REPEAT_SIGNAL_SECONDS = 1


async def wait_for_shutdown_signal():
    """Return once the process has been asked to stop.

    A signal arriving more than ``REPEAT_SIGNAL_SECONDS`` later ends the process, so
    that a shutdown which hangs can still be stopped. One arriving sooner is ignored:
    the bootloader of a onefile build passes on signals which its child may already
    have had, as both are in one process group.

    The process exits itself, rather than leaving the signals at their defaults, as
    Linux drops a signal left at its default when sent to PID 1, as in a container.
    """
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for signum in SHUTDOWN_SIGNALS:
        # loop.add_signal_handler is not available on Windows
        signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))
    await stop.wait()
    stopped_at = time.monotonic()

    def force_exit(signum, _frame):
        if time.monotonic() - stopped_at > REPEAT_SIGNAL_SECONDS:
            try:
                # Not logged, as the logger is not safe to call from a signal handler
                os.write(
                    2, b"Forced exit during shutdown; unsaved draft edits may be lost\n"
                )
            finally:
                # The write raises if nothing is reading stderr any more
                os._exit(128 + signum)

    for signum in SHUTDOWN_SIGNALS:
        signal.signal(signum, force_exit)


async def main():
    # Installed first so crashes during startup are counted and reach stderr
    # (logging's last-resort handler). The durable file log and in-app buffer
    # handlers are attached later by DigiScriptServer.configure(), so errors in
    # this early window are not written to the log file (except in a PyInstaller
    # bundle, where configure_for_pyinstaller() covers it).
    install_exception_hooks(asyncio.get_running_loop())

    # Parse command-line options
    try:
        parse_command_line()
    except Exception as e:
        # In PyInstaller mode, some command-line parsing errors might occur
        # when users double-click the executable rather than run from command line
        if IS_FROZEN:
            print(f"Warning: Command-line parsing error: {e}")
            get_logger().warning(f"Command-line parsing error: {e}")
        else:
            raise e

    app = DigiScriptServer(
        port=options.port,
        debug=options.debug,
        settings_path=options.settings_path,
        skip_migrations=options.skip_migrations,
    )
    await app.configure()

    server = app.listen(options.port)
    get_logger().info(f"Listening on port: {options.port}")
    if options.debug:
        get_logger().warning("Running in debug mode")
    if IS_FROZEN:
        get_logger().info("Running as PyInstaller bundle")
    await wait_for_shutdown_signal()

    get_logger().info("Shutting down")
    server.stop()
    await app.room_manager.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
