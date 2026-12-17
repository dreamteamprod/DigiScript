#!/usr/bin/env python3
"""Smoke test a built DigiScript executable.

Usage: python dist/smoke_test.py <path to executable>

Source-only tests cannot see bundling faults (missing modules or data files, paths
inside the temporary extraction directory), so this starts the real executable.
Standard library only, so that it runs unchanged on every build platform.
"""

import argparse
import base64
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
import traceback
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT_DIR / "server"

# Onefile executables unpack themselves before starting, which is slow on some runners
STARTUP_TIMEOUT_SECONDS = 90

PATH_SETTINGS = (
    "db_path",
    "log_path",
    "db_log_path",
    "client_log_path",
    "compiled_script_path",
    "draft_script_path",
)

CREDENTIALS = {"username": "smoke", "password": "Smoke-Test-Passw0rd!"}
SHOW_NAME = "Smoke Test Show"

OLD_DATABASE = Path(__file__).resolve().parent / "fixtures" / "v0.10.1.sqlite-dump"
OLD_SCRIPT_LINES = ["To be or not to be", "That is the question"]
STALE_PATH_SETTINGS = ("client_log_path", "compiled_script_path", "draft_script_path")


class SmokeTestFailure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise SmokeTestFailure(message)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Server:
    def __init__(self, port):
        self.base_url = f"http://127.0.0.1:{port}"
        self.port = port

    def request(self, path, body=None, token=None):
        """:returns: ``(status, body bytes)``; error statuses do not raise."""
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, path, body=None, token=None, expected=200):
        status, content = self.request(path, body, token)
        check(status == expected, f"{path} returned {status}: {content[:300]!r}")
        return json.loads(content)


def stop_process_tree(process):
    """A onefile executable is a bootloader plus a child, so stop both."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            check=False,
            capture_output=True,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=15)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=15)


@contextmanager
def running_server(executable, home, output_path, *args):
    """Start the executable with all of its user directories inside ``home``."""
    port = free_port()
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData"),
        "DIGISCRIPT_TELEMETRY": "0",
    }
    with open(output_path, "ab") as output:
        process = subprocess.Popen(
            [str(executable), f"--port={port}", *args],
            cwd=home,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            server = Server(port)
            wait_until_healthy(server, process)
            yield server
        finally:
            stop_process_tree(process)


def wait_until_healthy(server, process):
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    last_response = None
    while time.monotonic() < deadline:
        check(
            process.poll() is None,
            f"Server exited during start-up with code {process.returncode}",
        )
        try:
            last_response = server.request("/api/v1/health")
            if last_response[0] == 200:
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise SmokeTestFailure(
        f"Server not healthy after {STARTUP_TIMEOUT_SECONDS}s, "
        f"last health response: {last_response}"
    )


def check_version(server):
    with open(SERVER_DIR / "pyproject.toml", "rb") as file_pointer:
        expected = tomllib.load(file_pointer)["project"]["version"]
    actual = server.json("/api/v1/health")["version"]
    check(actual == expected, f"Reported version {actual}, expected {expected}")


def check_data_paths(home):
    """Nothing that must survive a restart may live outside the user's directory."""
    found = list(home.rglob("digiscript.json"))
    check(len(found) == 1, f"Expected one settings file under {home}, found {found}")
    settings = json.loads(found[0].read_text(encoding="utf-8"))
    sandbox = os.path.realpath(home) + os.sep
    for key in PATH_SETTINGS:
        value = settings[key].removeprefix("sqlite:///")
        check(
            os.path.realpath(value).startswith(sandbox),
            f"Setting {key} is outside the user directory: {value}",
        )


def check_frontend(server):
    status, page = server.request("/")
    check(status == 200, f"/ returned {status}")
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.decode())
    check(assets, "No assets referenced by the front page")
    for path in [*assets, "/favicon.ico", "/favicon.svg", "/docs/manifest.json"]:
        status, content = server.request(path)
        check(status == 200 and content, f"{path} returned {status}")


def source_api_routes():
    """:returns: The path of every ``@ApiRoute`` declared in the controllers."""
    routes = []
    declared = 0
    for path in (SERVER_DIR / "controllers").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        declared += len(re.findall(r"^@ApiRoute\(", source, re.MULTILINE))
        routes += [
            f"/api/v{version}/{route.removeprefix('/')}"
            for route, version in re.findall(
                r'^@ApiRoute\(\s*"([^"]+)",\s*ApiVersion\.V(\d+)',
                source,
                re.MULTILINE,
            )
        ]
    check(routes and len(routes) == declared, "Could not parse every @ApiRoute")
    return sorted(routes)


def check_api_routes(server):
    """Controllers are discovered at runtime, which bundling can silently break."""
    not_found = {"message": "404 not found"}
    control = server.json("/api/v1/no-such-route", expected=404)
    check(control == not_found, f"Unexpected response for unknown route: {control}")
    for route in source_api_routes():
        status, content = server.request(route)
        check(status < 500, f"{route} returned {status}")
        check(
            status != 404 or json.loads(content) != not_found,
            f"{route} is not registered in the executable",
        )


def check_websocket(server):
    key = base64.b64encode(os.urandom(16)).decode()
    request = (
        "GET /api/v1/ws HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{server.port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", server.port), timeout=30) as sock:
        sock.sendall(request.encode())
        received = b""
        # The server speaks first, so wait for a message as well as the handshake
        while b'"OP"' not in received:
            chunk = sock.recv(4096)
            check(chunk, f"Websocket closed early: {received[:300]!r}")
            received += chunk
    check(b" 101 " in received, f"Websocket not upgraded: {received[:300]!r}")


def log_in(server):
    token = server.json("/api/v1/auth/login", CREDENTIALS)["access_token"]
    server.json("/api/v1/auth", token=token)
    return token


def source_migration_head():
    """:returns: The revision the source migrations end at."""
    revisions, superseded = set(), set()
    for path in (SERVER_DIR / "alembic_config" / "versions").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        revisions.update(re.findall(r'^revision\b[^=]*=\s*"(\w+)"', source, re.M))
        for line in re.findall(r"^down_revision\b[^=]*=(.*)$", source, re.M):
            superseded.update(re.findall(r'"(\w+)"', line))
    heads = revisions - superseded
    check(len(heads) == 1, f"Expected one migration head, found {heads}")
    return [(heads.pop(),)]


def check_database_schema(database):
    """Every model has a table, and the schema is at the source's latest revision."""
    revision = schema_revision(database)
    expected = source_migration_head()
    check(revision == expected, f"Database is at {revision}, expected {expected}")

    models = set()
    for path in (SERVER_DIR / "models").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        models.update(re.findall(r'^\s+__tablename__ = "(\w+)"', source, re.M))
    connection = sqlite3.connect(database)
    try:
        query = "SELECT name FROM sqlite_master WHERE type = 'table'"
        tables = {name for (name,) in connection.execute(query)}
    finally:
        connection.close()
    check(models and models <= tables, f"Tables missing: {models - tables}")


def schema_revision(database):
    connection = sqlite3.connect(database)
    try:
        return connection.execute("SELECT version_num FROM alembic_version").fetchall()
    finally:
        connection.close()


def check_data_survived(server):
    log_in(server)
    names = [show["name"] for show in server.json("/api/v1/shows")["shows"]]
    check(SHOW_NAME in names, f"Show was lost: {names}")


def check_password_reset(server, token):
    """Temporary passwords come from a word list shipped as a data file."""
    user = {**CREDENTIALS, "username": "reset-me", "is_admin": False}
    server.json("/api/v1/auth/create", user, token=token)
    users = server.json("/api/v1/auth/users", token=token)["users"]
    user_id = next(u["id"] for u in users if u["username"] == user["username"])
    server.json("/api/v1/auth/reset-password", {"user_id": user_id}, token=token)


def test_fresh_install(executable, home, output_path):
    print("First start with default settings")
    with running_server(executable, home, output_path) as server:
        check_version(server)
        check_data_paths(home)
        check_frontend(server)
        check_api_routes(server)
        check_websocket(server)

        server.json("/api/v1/auth/create", {**CREDENTIALS, "is_admin": True})
        token = log_in(server)
        show = {
            "name": SHOW_NAME,
            "start": "2030-01-01",
            "end": "2030-01-02",
            "script_mode": 1,
        }
        server.json("/api/v1/show", show, token=token)
        check_password_reset(server, token)

    print("Restart against the same data")
    with running_server(executable, home, output_path) as server:
        check_data_paths(home)
        check_data_survived(server)

    check_database_schema(next(home.rglob("digiscript.sqlite")))


def test_database_upgrade(executable, workdir, output_path):
    """Make the executable run its bundled migrations against an old install's data."""
    print("Start against a v0.10.1 database")
    home = workdir / "upgrade-home"
    home.mkdir()
    database = workdir / "old.sqlite"
    connection = sqlite3.connect(database)
    try:
        connection.executescript(OLD_DATABASE.read_text(encoding="utf-8"))
    finally:
        connection.close()
    settings = workdir / "upgrade.json"
    # Old executables saved paths into their temporary extraction directory
    stale_paths = {key: f"/tmp/_MEI000000/conf/{key}" for key in STALE_PATH_SETTINGS}
    settings.write_text(
        json.dumps(
            {"db_path": f"sqlite:///{database}", "current_show": 1, **stale_paths}
        )
    )

    with running_server(
        executable, home, output_path, f"--settings_path={settings}"
    ) as server:
        check_data_survived(server)
        page = server.json("/api/v1/show/script?page=1", token=log_in(server))
        lines = [line["line_parts"][0]["line_text"] for line in page["lines"]]
        check(lines == OLD_SCRIPT_LINES, f"Script was not preserved: {lines}")
    check_database_schema(database)

    saved = json.loads(settings.read_text(encoding="utf-8"))
    sandbox = os.path.realpath(home) + os.sep
    for key in STALE_PATH_SETTINGS:
        check(
            os.path.realpath(saved[key]).startswith(sandbox),
            f"Stale setting {key} was not reset: {saved[key]}",
        )


def print_diagnostics(workdir, output_path):
    for path in sorted({output_path, *workdir.rglob("*.log")}):
        if path.is_file():
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            print(f"\n----- {path.name} (last 80 lines) -----")
            print("\n".join(lines[-80:]))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("executable", type=Path)
    executable = parser.parse_args().executable.resolve()

    # Server logs may hold characters the Windows console cannot encode
    sys.stdout.reconfigure(errors="replace", line_buffering=True)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
        workdir = Path(temp_dir)
        output_path = workdir / "server-output.log"
        home = workdir / "home"
        home.mkdir()
        try:
            test_fresh_install(executable, home, output_path)
            test_database_upgrade(executable, workdir, output_path)
        except Exception as error:
            print(f"\nSMOKE TEST FAILED: {error!r}")
            traceback.print_exc(file=sys.stdout)
            print_diagnostics(workdir, output_path)
            return 1

    print("Smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
