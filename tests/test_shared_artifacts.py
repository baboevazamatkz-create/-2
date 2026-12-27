"""Shared Word form and proof: real bytes, exact dependencies, no reissue after revoke."""

import json
import os
import tempfile
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "shared-artifacts.sqlite3")
from test_shared_library import grant, project, promote, session, snapshot, upload

from server.storage import database


def form():
    d = Document()
    d.add_heading("Карта выдержки", 1)
    d.add_paragraph("{{Работы}}")
    d.add_paragraph("{{Требуется}}")
    b = BytesIO()
    d.save(b)
    return b.getvalue()


class SharedArtifact(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.a = project(self.c, "Источник")
        self.b = project(self.c, "Стенд выдержки")
        self.form_bytes = form()
        self.rule_bytes = "Работы: Проверка герметичности трубопровода\nТребуется: выдержка 71 минут".encode()
        self.form = self.share("Карта.docx", self.form_bytes, "custom_form")
        self.rule = self.share("Регламент.txt", self.rule_bytes, "standard")
        upload(
            self.c,
            self.b,
            "Журнал.txt",
            "Вид работ: Проверка герметичности трубопровода\nДата работ: 13.09.2025".encode(),
            "project",
            "site",
            "journal",
        )
        self.q = "Составь карту выдержки: Проверка герметичности трубопровода"

    def share(self, name, content, kind):
        original = upload(self.c, self.a, name, content, "knowledge", "rules", kind)
        rev = (
            promote(self.c, self.a, original, "knowledge", "rules")
            .raise_for_status()
            .json()
        )
        link = (
            grant(self.c, self.b, rev["id"], "rules")
            .raise_for_status()
            .json()["granted"]
        )
        return rev["id"], link

    def draft(self):
        result = (
            self.c.post(self.b + "/command", json={"query": self.q, "automatic": True})
            .raise_for_status()
            .json()
        )
        return next(
            d
            for d in result["project"]["drafts"]
            if d["id"] == result["result"]["draft"]
        )

    def revoke_rule(self):
        self.c.delete(
            self.b + "/shared-sources/" + self.rule[1],
            params={"version": snapshot(self.c, self.b)["project"]["version"]},
        ).raise_for_status()

    def test_shared_form_and_requirement_dossier_reissue_revoke(self):
        draft = self.draft()
        self.assertEqual(
            draft["stage"], "verified", (draft["warnings"], draft.get("failure"))
        )
        self.assertEqual(draft["activeTemplate"], self.form[1])
        self.assertEqual(draft["fields"]["Требуется"]["libraryRevision"], self.rule[0])
        self.assertEqual(draft["fields"]["Требуется"]["doc"], self.rule[1])
        url = self.b + "/orders/" + draft["id"]
        word = self.c.get(url + "/word").raise_for_status().content
        self.assertEqual(sha256(word).hexdigest(), draft["artifact"]["sha256"])
        self.assertIn(
            "выдержка 71 минут",
            "\n".join(p.text for p in Document(BytesIO(word)).paragraphs),
        )
        content = self.c.get(url + "/package").raise_for_status().content
        with ZipFile(BytesIO(content)) as z:
            manifest = json.loads(z.read("manifest.json"))
            for (revision, link), raw in (
                (self.form, self.form_bytes),
                (self.rule, self.rule_bytes),
            ):
                row = manifest["sources"][link]
                self.assertEqual(row["libraryRevision"], revision)
                self.assertEqual(z.read(row["file"]), raw)
                self.assertEqual(sha256(raw).hexdigest(), row["sha256"])
            self.assertEqual(len(manifest["sharedDependencies"]), 2)
        self.assertEqual(self.c.get(url + "/word").raise_for_status().content, word)
        repeated = (
            self.c.post(self.b + "/command", json={"query": "Пришли файл"})
            .raise_for_status()
            .json()
        )
        self.assertEqual(repeated["result"]["kind"], "download")
        self.assertEqual(self.c.get(url + "/word").raise_for_status().content, word)
        with database() as con:
            rows = con.execute(
                "SELECT grant_id,revision FROM artifact_shared_dependencies WHERE task=?",
                (draft["id"],),
            ).fetchall()
            self.assertEqual(
                {(r["revision"], r["grant_id"]) for r in rows}, {self.form, self.rule}
            )

        def revoke_during_preview(*_):
            self.revoke_rule()
            return {"image": "not-delivered"}

        with patch("server.preview.page", side_effect=revoke_during_preview):
            response = self.c.get(
                url + "/preview/1", params={"sha": draft["artifact"]["sha256"]}
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)
        self.assertEqual(
            self.c.get(
                url + "/preview/1", params={"sha": draft["artifact"]["sha256"]}
            ).status_code,
            409,
        )
        invalid = self.draft()
        self.assertEqual(invalid["id"], draft["id"])
        self.assertEqual(invalid["stage"], "blocked")
        self.assertFalse(invalid["artifact"])
        self.assertNotIn("выдержка 71 минут", json.dumps(invalid, ensure_ascii=False))
        self.assertEqual(self.c.get(url + "/word").status_code, 409)

    def test_dependency_corruption_rejected_even_if_grant_live(self):
        draft = self.draft()
        self.assertEqual(
            draft["stage"], "verified", (draft["warnings"], draft.get("failure"))
        )
        with database() as con:
            con.execute(
                "DELETE FROM artifact_shared_dependencies WHERE task=? AND grant_id=?",
                (draft["id"], self.rule[1]),
            )
        url = self.b + "/orders/" + draft["id"]
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)

    def test_shared_blob_corruption_and_library_revoke(self):
        draft = self.draft()
        self.assertEqual(draft["stage"], "verified")
        url = self.b + "/orders/" + draft["id"]
        outsider = session()
        self.assertEqual(outsider.get(url + "/word").status_code, 404)
        with database() as con:
            con.execute(
                "UPDATE shared_blobs SET data=? WHERE id=(SELECT blob FROM shared_revisions WHERE id=?)",
                (b"corrupt synthetic", self.rule[0]),
            )
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)
        self.c.delete("/api/shared-library/" + self.rule[0]).raise_for_status()
        self.assertEqual(self.c.get(url + "/word").status_code, 409)

    def test_revocation_during_zip_assembly_rechecks_before_response(self):
        draft = self.draft()
        self.assertEqual(draft["stage"], "verified")
        url = self.b + "/orders/" + draft["id"]
        from server import dossier

        original = dossier.assemble_zip

        # The first SQLite read transaction is intentionally concurrent. WAL lets
        # revocation commit before the second authorization check.
        def during_zip(*args):
            content = original(*args)
            self.revoke_rule()
            return content

        with patch("server.dossier.assemble_zip", side_effect=during_zip):
            self.assertEqual(self.c.get(url + "/package").status_code, 409)
