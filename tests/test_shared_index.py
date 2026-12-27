"""Actual local E5 revision index reuse; all inputs and credentials are synthetic."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "shared-index.sqlite3")
from test_shared_library import grant, project, promote, session, snapshot, upload

from server import knowledge, rag
from server.storage import DB, database, identity


class SharedIndex(unittest.TestCase):
    @unittest.skipUnless(knowledge.semantic_enabled(), "Локальная E5 не установлена")
    def test_real_e5_persisted_once_and_live_grants(self):
        c = session()
        src = project(c, "База испытаний")
        p1 = project(c, "Стенд Север")
        p2 = project(c, "Стенд Юг")
        other = project(c, "Без доступа")
        raw = "Норматив испытаний.\nКонтрольная выдержка: синтетический МАРКЕРСАПФИР семь минут.".encode()
        d = upload(c, src, "Норма.txt", raw, "knowledge", "rules", "standard")
        revision = (
            promote(c, src, d, "knowledge", "rules").raise_for_status().json()["id"]
        )
        r1 = grant(c, p1, revision, "rules").raise_for_status().json()["granted"]
        count = c.post(p1 + "/index").raise_for_status().json()[r1]
        self.assertGreater(count, 0)
        owner = identity(c.headers["Authorization"])
        with database() as con:
            indices = con.execute(
                "SELECT n FROM shared_index WHERE owner=? AND revision=? AND model=?",
                (owner, revision, rag.MODEL),
            ).fetchall()
            self.assertEqual([r["n"] for r in indices], [count])
            v = con.execute(
                "SELECT vector FROM shared_vectors WHERE owner=? AND revision=? AND model=? ORDER BY idx",
                (owner, revision, rag.MODEL),
            ).fetchall()
            self.assertEqual(len(v), count)
            for row in v:
                a = np.frombuffer(row["vector"], dtype="<f4")
                self.assertEqual(a.shape, (384,))
                self.assertTrue(np.isfinite(a).all())
                self.assertAlmostEqual(float(np.linalg.norm(a)), 1.0, places=3)
        original = knowledge.encode

        def no_passage_reencode(texts):
            self.assertFalse(
                any(t.startswith("passage: ") for t in texts),
                "Повторная векторизация общей редакции",
            )
            return original(texts)

        with patch.object(knowledge, "encode", side_effect=no_passage_reencode):
            r2 = grant(c, p2, revision, "rules").raise_for_status().json()["granted"]
            self.assertNotEqual(r1, r2)
            self.assertEqual(c.post(p2 + "/index").raise_for_status().json()[r2], count)
        for p, g in ((p1, r1), (p2, r2)):
            hits = (
                c.get(p + "/search", params={"q": "МАРКЕРСАПФИР"})
                .raise_for_status()
                .json()
            )
            self.assertEqual(hits[0]["doc"], g)
            self.assertEqual(hits[0]["libraryRevision"], revision)
            self.assertEqual(hits[0]["ranking"], "hybrid")
        with database() as con:
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_index WHERE owner=? AND revision=?",
                    (owner, revision),
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_vectors WHERE owner=? AND revision=?",
                    (owner, revision),
                ).fetchone()[0],
                count,
            )
            for p in (p1, p2):
                self.assertEqual(
                    con.execute(
                        "SELECT count(*) FROM local_vectors WHERE project=?",
                        (p.split("/")[-1],),
                    ).fetchone()[0],
                    0,
                )
        self.assertEqual(
            c.get(other + "/search", params={"q": "МАРКЕРСАПФИР"}).json(), []
        )
        stranger = session()
        self.assertEqual(stranger.get(p1 + "/index").status_code, 404)
        self.assertEqual(
            stranger.get(p1 + "/search", params={"q": "МАРКЕРСАПФИР"}).status_code, 404
        )
        code = """
import os
from unittest.mock import patch
from fastapi.testclient import TestClient
from server.main import app
from server import knowledge
original=knowledge.encode
def check(texts):
    assert all(not x.startswith('passage: ') for x in texts),texts
    return original(texts)
c=TestClient(app, client=("127.0.0.1", 50000));c.headers['Authorization']=os.environ['BIS_TEST_AUTH']
with patch.object(knowledge,'encode',side_effect=check):
    hit=c.get(os.environ['BIS_TEST_PROJECT']+'/search',params={'q':'МАРКЕРСАПФИР'}).raise_for_status().json()[0]
    assert hit['ranking']=='hybrid' and hit['libraryRevision']==os.environ['BIS_TEST_REV'],hit
"""
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env={
                **os.environ,
                "STROYSVOD_DB": str(DB),
                "BIS_TEST_AUTH": c.headers["Authorization"],
                "BIS_TEST_PROJECT": p2,
                "BIS_TEST_REV": revision,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        with patch.object(knowledge, "semantic_enabled", return_value=False):
            hit = (
                c.get(p2 + "/search", params={"q": "МАРКЕРСАПФИР"})
                .raise_for_status()
                .json()[0]
            )
            self.assertEqual(hit["ranking"], "lexical")
        with database() as con:
            con.execute(
                "DELETE FROM shared_vectors WHERE owner=? AND revision=? AND model=? AND idx=0",
                (owner, revision, rag.MODEL),
            )
        hit = (
            c.get(p2 + "/search", params={"q": "МАРКЕРСАПФИР"})
            .raise_for_status()
            .json()[0]
        )
        self.assertEqual(hit["ranking"], "lexical")
        self.assertEqual(c.post(p2 + "/index").raise_for_status().json()[r2], count)
        with database() as con:
            con.execute(
                "UPDATE shared_vectors SET vector=? WHERE owner=? AND revision=? AND idx=0",
                (np.full(384, np.nan, dtype="<f4").tobytes(), owner, revision),
            )
        self.assertNotIn(r2, c.get(p2 + "/index").raise_for_status().json())
        self.assertEqual(
            c.get(p2 + "/search", params={"q": "МАРКЕРСАПФИР"})
            .raise_for_status()
            .json()[0]["ranking"],
            "lexical",
        )
        self.assertEqual(c.post(p2 + "/index").raise_for_status().json()[r2], count)
        c.delete(
            p1 + "/shared-sources/" + r1,
            params={"version": snapshot(c, p1)["project"]["version"]},
        ).raise_for_status()
        self.assertEqual(c.get(p1 + "/search", params={"q": "МАРКЕРСАПФИР"}).json(), [])
        self.assertEqual(c.get(p1 + "/index").json(), {})
        self.assertEqual(
            c.get(p2 + "/search", params={"q": "МАРКЕРСАПФИР"})
            .raise_for_status()
            .json()[0]["ranking"],
            "hybrid",
        )
        c.delete("/api/shared-library/" + revision).raise_for_status()
        self.assertEqual(c.get(p2 + "/search", params={"q": "МАРКЕРСАПФИР"}).json(), [])
        self.assertEqual(c.get(p2 + "/index").json(), {})
        with database() as con:
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_index WHERE revision=?", (revision,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_vectors WHERE revision=?", (revision,)
                ).fetchone()[0],
                0,
            )

    @unittest.skipUnless(knowledge.semantic_enabled(), "Локальная E5 не установлена")
    def test_revocation_during_real_passage_encoding_prevents_publication(self):
        c = session()
        src = project(c, "Учебная база")
        dst = project(c, "Учебный получатель")
        doc = upload(
            c,
            src,
            "Общий норматив.txt",
            "Норматив. Требуется: СИНТЕТИЧЕСКИЙ ТЕСТ".encode(),
            "knowledge",
            "rules",
            "standard",
        )
        rev = promote(c, src, doc, "knowledge", "rules").raise_for_status().json()["id"]
        original = knowledge.encode
        revoked = []

        def during_encode(texts):
            result = original(texts)
            if any(t.startswith("passage: ") for t in texts) and not revoked:
                c.delete("/api/shared-library/" + rev).raise_for_status()
                revoked.append(True)
            return result

        with patch.object(knowledge, "encode", side_effect=during_encode):
            grant(c, dst, rev, "rules").raise_for_status()
        self.assertEqual(revoked, [True])
        self.assertEqual(c.get(dst + "/index").raise_for_status().json(), {})
        self.assertEqual(
            c.get(dst + "/search", params={"q": "СИНТЕТИЧЕСКИЙ ТЕСТ"})
            .raise_for_status()
            .json(),
            [],
        )
        with database() as con:
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_index WHERE revision=?", (rev,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_vectors WHERE revision=?", (rev,)
                ).fetchone()[0],
                0,
            )
