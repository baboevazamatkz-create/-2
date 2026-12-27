"""Run browser collaboration tests against a new temporary synthetic account DB."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="bis-account-browser-") as folder:
        env = dict(
            os.environ,
            BIS_AUTH_MODE="account",
            BIS_ACCEPTANCE="0",
            BIS_LAB="0",
            BIS_ACCOUNT_E2E="isolated",
            STROYSVOD_DB=str(Path(folder) / "synthetic.sqlite3"),
        )
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from server.auth import create_account; "
                    "create_account('owner.fixture','synthetic browser owner fixture password'); "
                    "create_account('member.fixture','synthetic browser member fixture password')"
                ),
            ],
            env=env,
            cwd=ROOT,
            check=True,
        )
        npm = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
        if not npm:
            raise RuntimeError("npm не найден")
        subprocess.run([npm, "run", "build"], env=env, cwd=ROOT, check=True)
        return subprocess.run(
            [
                npm,
                "exec",
                "--",
                "playwright",
                "test",
                "-c",
                "playwright.account.config.ts",
            ],
            env=env,
            cwd=ROOT,
            check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
