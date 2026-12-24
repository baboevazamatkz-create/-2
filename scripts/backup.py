"""Consistent read-only SQLite snapshot. Never overwrite a database."""

import os
import sqlite3
import sys
from pathlib import Path


def backup(source: Path, target: Path):
    source = source.resolve(strict=True)
    target = target.resolve()
    if not source.is_file():
        raise ValueError("Ожидался файл базы")
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Ошибка целостности резервной копии")
        finally:
            dst.close()
    finally:
        src.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python scripts/backup.py исходная.sqlite3 копия.sqlite3")
    backup(Path(sys.argv[1]), Path(sys.argv[2]))
    print("Резервная копия проверена")
