"""A new registry schema must not mutate existing project or file contents."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


class RegistrySchemaUpgrade(unittest.TestCase):
    def test_old_schema_bootstrap_twice_keeps_data_and_private_cards(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old-synthetic.sqlite"
            state = json.dumps(
                {
                    "id": "sample-project",
                    "version": 3,
                    "blocks": [
                        {"id": "root", "type": "project", "name": "Макет"},
                        {"id": "org", "type": "organization", "name": "ООО Макет"},
                    ],
                    "docs": [],
                    "drafts": [],
                },
                ensure_ascii=False,
            )
            payload = "Синтетический исходный документ\n".encode()
            digest = hashlib.sha256(payload).hexdigest()
            with closing(sqlite3.connect(path)) as con, con:
                con.executescript("""
                    CREATE TABLE owners(id TEXT PRIMARY KEY,role TEXT,active TEXT);
                    CREATE TABLE projects(id TEXT PRIMARY KEY,owner TEXT,name TEXT,state TEXT);
                    CREATE TABLE files(project TEXT,doc TEXT,data BLOB,PRIMARY KEY(project,doc));
                """)
                con.execute(
                    "INSERT INTO owners VALUES (?,?,?)",
                    ("test-owner", "Заказчик", "sample-project"),
                )
                con.execute(
                    "INSERT INTO projects VALUES (?,?,?,?)",
                    ("sample-project", "test-owner", "Макет", state),
                )
                con.execute(
                    "INSERT INTO files VALUES (?,?,?)",
                    ("sample-project", "source", payload),
                )
            env = {**os.environ, "STROYSVOD_DB": str(path), "BIS_LAB": "0"}
            for _ in range(2):
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        (
                            "from server.storage import database\n"
                            "with database() as con:\n"
                            "    assert con.execute('PRAGMA foreign_keys').fetchone()[0] == 1"
                        ),
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
                with closing(sqlite3.connect(path)) as con, con:
                    self.assertEqual(
                        con.execute("SELECT state FROM projects").fetchone()[0], state
                    )
                    self.assertEqual(
                        con.execute("SELECT * FROM owners").fetchall(),
                        [("test-owner", "Заказчик", "sample-project")],
                    )
                    self.assertEqual(
                        hashlib.sha256(
                            con.execute("SELECT data FROM files").fetchone()[0]
                        ).hexdigest(),
                        digest,
                    )
                    self.assertEqual(
                        con.execute("SELECT count(*) FROM organizations").fetchone()[0],
                        0,
                    )
                    self.assertEqual(
                        con.execute(
                            "SELECT count(*) FROM project_organization_bindings"
                        ).fetchone()[0],
                        0,
                    )
