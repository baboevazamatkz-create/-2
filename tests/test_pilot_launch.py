"""Actual loopback startup from an isolated clean copy, without models or external API."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform in {"linux", "win32"}, "Supported account pilot")
class PilotLaunch(unittest.TestCase):
    def test_clean_account_pilot_ignores_inherited_mode_and_database(self):
        with tempfile.TemporaryDirectory(prefix="bis-pilot-test-") as tmp:
            parent = Path(tmp)
            root = parent / "checkout"
            root.mkdir()
            for name in ("scripts", "server"):
                shutil.copytree(
                    ROOT / name,
                    root / name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
            # A minimal frontend fixture: browser build itself is verified separately.
            (root / "dist").mkdir()
            (root / "dist/index.html").write_text(
                "<head></head><body>synthetic pilot</body>"
            )
            (root / "dist/assets").mkdir()
            (root / "dist-web").mkdir()
            (root / "dist-web/index.html").write_text("<html>synthetic viewer</html>")
            (root / "public").mkdir()
            outside = parent / "untouched.sqlite3"
            marker = secrets.token_bytes(32)
            outside.write_bytes(marker)
            windows = sys.platform == "win32"
            db = root / ".data" / ("account-pilot-win.sqlite3" if windows else "account-pilot.sqlite3")
            env = {
                **os.environ,
                "BIS_AUTH_MODE": "demo",
                "BIS_LAB": "1",
                "BIS_ACCEPTANCE": "0",
                "STROYSVOD_DB": str(outside),
                "PYTHONUTF8": "1",
            }
            launch = [sys.executable, "scripts/pilot.py", "serve", "--lexical"]
            with closing(socket.socket()) as trial:
                trial.bind(("127.0.0.1", 0))
                port = trial.getsockname()[1]
            launch += ["--port", str(port)]
            if windows:
                refused = subprocess.run(launch, cwd=root, env=env, capture_output=True, encoding="utf-8", timeout=15)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("--windows-pilot", refused.stderr)
                self.assertFalse(db.exists())
                launch.append("--windows-pilot")
            # No accounts means no listening application and no automatic registration.
            stopped = subprocess.run(
                launch,
                check=False,
                cwd=root,
                env=env,
                timeout=30,
                encoding="utf-8",
                capture_output=True,
            )
            self.assertNotEqual(stopped.returncode, 0)
            self.assertIn("Сначала оператор должен создать аккаунт", stopped.stderr)
            self.assertEqual(outside.read_bytes(), marker)
            password = secrets.token_urlsafe(24)
            provisioned = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from server.auth import create_account;import sys;"
                        "create_account('fixture.operator',sys.stdin.read())"
                    ),
                ],
                check=False,
                cwd=root,
                env={
                    **env,
                    "BIS_AUTH_MODE": "account",
                    "BIS_LAB": "0",
                    "STROYSVOD_DB": str(db),
                },
                encoding="utf-8",
                input=password,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(provisioned.returncode, 0, provisioned.stderr)
            endpoint = f"http://127.0.0.1:{port}"
            opener = build_opener(ProxyHandler({}))

            def request(path, *, data=None, token=None):
                headers = {"Content-Type": "application/json"}
                if token:
                    headers["Authorization"] = "Bearer " + token
                req = Request(
                    endpoint + path,
                    headers=headers,
                    data=None if data is None else json.dumps(data).encode(),
                )
                try:
                    with opener.open(req, timeout=3) as response:
                        return response.status, response.read()
                except HTTPError as exc:
                    return exc.code, exc.read()

            with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as log:
                proc = subprocess.Popen(
                    launch,
                    cwd=root,
                    env=env,
                    text=True,
                    stdout=log,
                    stderr=log,
                )
                try:
                    for _ in range(100):
                        if proc.poll() is not None:
                            log.seek(0)
                            self.fail(log.read())
                        try:
                            code, body = request("/api/auth/mode")
                            if code == 200:
                                break
                        except (OSError, URLError):
                            time.sleep(0.1)
                    else:
                        self.fail("Local pilot did not start")
                    self.assertEqual(json.loads(body), {"mode": "account"})
                    self.assertIn(b"bis-account", request("/")[1])
                    self.assertEqual(request("/api/workspace")[0], 401)
                    self.assertEqual(request("/api/session", data={})[0], 403)
                    self.assertEqual(request("/api/auth/register", data={})[0], 401)
                    code, body = request(
                        "/api/auth/login",
                        data={"username": "fixture.operator", "password": password},
                    )
                    self.assertEqual(code, 200)
                    workspace = json.loads(body)
                    token = workspace["token"]
                    self.assertFalse(workspace["project"]["docs"])
                    if windows:
                        self.assertFalse(workspace["canPreview"])
                    self.assertEqual(request("/api/workspace", token=token)[0], 200)
                    self.assertEqual(request("/mcp", token=token)[0], 403)
                    self.assertEqual(request("/api/p/" + workspace["project"]["id"] + "/integrations", token=token)[0], 404)
                    self.assertEqual(outside.read_bytes(), marker)
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=10)
                log.seek(0)
                result = log.read()
                self.assertIn("Windows: локальный учебный пилот" if windows else "seccomp", result)
                self.assertNotIn(password, result)
                self.assertNotIn(token, result)
