"""Exercise the delivered Windows batch launcher on a fresh synthetic CI copy."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
if sys.platform != "win32":
    raise SystemExit("Native Windows launcher test requires Windows")
data = ROOT / ".data"
account_db = data / "account-pilot-win.sqlite3"
test_db = data / "no-login-test.sqlite3"
for path in (account_db, test_db):
    if path.exists():
        raise SystemExit(f"Refusing to run outside a fresh test checkout: {path.name}")
data.mkdir(exist_ok=True)
marker = secrets.token_bytes(32)
account_db.write_bytes(marker)
opener = build_opener(ProxyHandler({}))
base = "http://127.0.0.1:3116"


def request(path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(
        base + path,
        headers=headers,
        data=None if body is None else json.dumps(body).encode(),
    )
    try:
        with opener.open(req, timeout=3) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


try:
    with tempfile.TemporaryFile(mode="w+b") as log:
        proc = subprocess.Popen(
            ["cmd.exe", "/d", "/c", "START-BIS-TEST.cmd", "--no-browser"],
            cwd=ROOT,
            env={**os.environ, "PYTHONUTF8": "1"},
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
        )
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError(log.read().decode("utf-8", "replace"))
                try:
                    if request("/api/auth/mode")[0] == 200:
                        break
                except (OSError, URLError):
                    time.sleep(0.1)
            else:
                log.seek(0)
                raise RuntimeError(log.read().decode("utf-8", "replace"))
            assert json.loads(request("/api/auth/mode")[1]) == {"mode": "demo"}
            code, html = request("/")
            assert code == 200 and b'bis-account' not in html
            code, raw = request("/api/session", {})
            assert code == 200, raw
            workspace = json.loads(raw)
            assert not workspace["project"]["docs"]
            token = workspace["token"]
            pid = workspace["project"]["id"]
            assert request("/api/workspace", token=token)[0] == 200
            assert request("/api/p/" + pid + "/integrations", token=token)[0] == 404
            assert request("/mcp", token=token)[0] == 403
            assert test_db.exists() and account_db.read_bytes() == marker
            print("PASS: native batch launcher, no password, separate synthetic DB, external integrations blocked")
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False, capture_output=True)
                proc.wait(timeout=15)
finally:
    if account_db.exists() and account_db.read_bytes() == marker:
        account_db.unlink()
