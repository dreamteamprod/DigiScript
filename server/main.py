#!/usr/bin/env python3
import asyncio
import logging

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

    app.listen(options.port)
    get_logger().info(f"Listening on port: {options.port}")
    if options.debug:
        get_logger().warning("Running in debug mode")
    if IS_FROZEN:
        get_logger().info("Running as PyInstaller bundle")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
