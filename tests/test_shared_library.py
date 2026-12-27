"""Holdouts for explicit shared library read-only reuse on synthetic HTTP data."""

import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "shared.sqlite3")
from server.main import app
from server.storage import database, identity


def session():
    c = TestClient(app)
    c.headers["Authorization"] = (
        "Bearer " + c.post("/api/session").raise_for_status().json()["token"]
    )
    return c


def project(c, title, org=None):
    response = (
        c.post(
            "/api/projects?own=company",
            json={
                "project": {"name": title},
                "blocks": [
                    {"id": "site", "type": "object", "name": title},
                    {"id": "rules", "type": "knowledge", "name": "Нормы"},
                    {
                        "id": "company",
                        "type": "organization",
                        "kind": "Генподрядчик",
                        "name": "Фиктивный Маяк",
                    },
                ],
            },
        )
        .raise_for_status()
        .json()
    )
    p = "/api/p/" + response["project"]["id"]
    if org:
        c.post(
            p + "/organization-bindings/company",
            json={
                "organization": org,
                "role": "Генподрядчик",
                "version": response["project"]["version"],
            },
        ).raise_for_status()
    return p


def snapshot(c, p):
    return c.post(p + "/activate").raise_for_status().json()


def upload(c, p, name, raw, scope, block, kind, confirm=True):
    r = (
        c.post(
            p + "/upload",
            params={"scope": scope, "block": block},
            files={"file": (name, raw)},
        )
        .raise_for_status()
        .json()
    )
    key = r["uploaded"]
    d = c.get(p + "/docs/" + key).raise_for_status().json()
    if confirm:
        c.post(
            p + "/docs/" + key + "/review",
            json={
                "kind": kind,
                "scope": scope,
                "status": "confirmed",
                "version": d["revision"],
                "facts": [
                    {
                        "key": f["key"],
                        "ref": f["ref"],
                        "value": f["value"],
                        "state": "confirmed",
                    }
                    for f in d["facts"]
                ],
            },
        ).raise_for_status()
        d = c.get(p + "/docs/" + key).raise_for_status().json()
    return d


def promote(c, p, doc, scope, block):
    return c.post(
        p + "/docs/" + doc["id"] + "/promote",
        json={
            "scope": scope,
            "block": block,
            "revision": doc["revision"],
            "version": snapshot(c, p)["project"]["version"],
        },
    )


def grant(c, p, revision, block):
    return c.post(
        p + "/shared-sources",
        json={
            "revision": revision,
            "block": block,
            "version": snapshot(c, p)["project"]["version"],
        },
    )


class SharedLibrary(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.org = (
            self.c.post("/api/organizations", json={"name": "Фиктивный Маяк"})
            .raise_for_status()
            .json()["id"]
        )
        self.other_org = (
            self.c.post("/api/organizations", json={"name": "Фиктивный Маяк"})
            .raise_for_status()
            .json()["id"]
        )
        self.a = project(self.c, "Источник", self.org)
        self.b = project(self.c, "Приёмник", self.org)
        self.c2 = project(self.c, "Соседний", self.other_org)

    def test_knowledge_reuse_without_duplicate_upload_and_revoke(self):
        raw = "Норматив.\nКонтрольный регламент: МАРКЕРСИРЕНЬ".encode()
        d = upload(
            self.c, self.a, "Регламент.txt", raw, "knowledge", "rules", "standard"
        )
        rev = promote(self.c, self.a, d, "knowledge", "rules").raise_for_status().json()
        repeated = (
            promote(self.c, self.a, d, "knowledge", "rules").raise_for_status().json()
        )
        self.assertEqual(repeated["id"], rev["id"])
        self.assertEqual(rev["digest"], sha256(raw).hexdigest())
        self.assertEqual(
            self.c.get(self.b + "/search", params={"q": "МАРКЕРСИРЕНЬ"}).json(), []
        )
        result = grant(self.c, self.b, rev["id"], "rules").raise_for_status().json()
        key = result["granted"]
        self.assertTrue(result["sharedReadOnly"])
        self.assertFalse(result["project"]["docs"])
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").content, raw)
        self.assertEqual(
            self.c.get(self.b + "/docs/" + key).json()["libraryRevision"], rev["id"]
        )
        matches = (
            self.c.get(self.b + "/search", params={"q": "МАРКЕРСИРЕНЬ"})
            .raise_for_status()
            .json()
        )
        self.assertEqual(matches[0]["doc"], key)
        self.assertEqual(matches[0]["libraryRevision"], rev["id"])
        response = (
            self.c.post(
                self.b + "/command", json={"query": "Какой контрольный регламент?"}
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertIn("МАРКЕРСИРЕНЬ", response["answer"])
        self.assertEqual(response["sources"][0]["doc"], key)
        self.assertEqual(
            self.c.get(self.c2 + "/docs/" + key + "/file").status_code, 404
        )
        self.assertEqual(
            self.c.get(self.c2 + "/search", params={"q": "МАРКЕРСИРЕНЬ"}).json(), []
        )
        self.assertEqual(
            self.c.post(
                self.b + "/upload", files={"file": ("копия.txt", raw)}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.c.post(
                self.b + "/command",
                json={"query": "Составь АОСР по имеющимся документам"},
            ).status_code,
            409,
        )
        self.assertEqual(self.c.get(self.b + "/specification").status_code, 409)
        owner = identity(self.c.headers["Authorization"])
        with database() as con:
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM shared_blobs WHERE owner=?", (owner,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                con.execute(
                    "SELECT count(*) FROM files WHERE project=?",
                    (result["project"]["id"],),
                ).fetchone()[0],
                0,
            )
            state = con.execute(
                "SELECT state FROM projects WHERE id=?", (result["project"]["id"],)
            ).fetchone()[0]
            self.assertNotIn("МАРКЕРСИРЕНЬ", state)
        version = snapshot(self.c, self.b)["project"]["version"]
        self.c.delete(
            self.b + "/shared-sources/" + key, params={"version": version}
        ).raise_for_status()
        self.assertEqual(
            self.c.get(self.b + "/search", params={"q": "МАРКЕРСИРЕНЬ"}).json(), []
        )
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").status_code, 404)
        self.assertFalse(snapshot(self.c, self.b)["sharedReadOnly"])

    def test_organization_scope_and_source_revision_revocation(self):
        raw = "Карточка организации.\nРеквизиты: СИНТЕТИЧЕСКИЙИНДЕКС".encode()
        d = upload(
            self.c, self.a, "Карточка.txt", raw, "organization", "company", "card"
        )
        r = (
            promote(self.c, self.a, d, "organization", "company")
            .raise_for_status()
            .json()
        )
        self.assertEqual(r["organization"], self.org)
        self.assertEqual(grant(self.c, self.c2, r["id"], "company").status_code, 403)
        self.assertEqual(grant(self.c, self.b, r["id"], "rules").status_code, 400)
        outsider = session()
        their_p = project(outsider, "Другой пользователь")
        self.assertEqual(outsider.get("/api/shared-library").json(), [])
        self.assertEqual(grant(outsider, their_p, r["id"], "company").status_code, 404)
        self.assertEqual(
            outsider.delete("/api/shared-library/" + r["id"]).status_code, 404
        )
        key = (
            grant(self.c, self.b, r["id"], "company")
            .raise_for_status()
            .json()["granted"]
        )
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").content, raw)
        self.assertEqual(
            outsider.get(self.b + "/docs/" + key + "/file").status_code, 404
        )
        self.c.post(
            self.a + "/docs/" + d["id"] + "/review",
            json={"status": "rejected", "facts": [], "version": d["revision"]},
        ).raise_for_status()
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").status_code, 404)
        self.assertEqual(
            self.c.get(self.b + "/search", params={"q": "СИНТЕТИЧЕСКИЙИНДЕКС"}).json(),
            [],
        )
        self.assertFalse(self.c.get("/api/shared-library").json()[0]["available"])
        self.assertEqual(grant(self.c, self.b, r["id"], "company").status_code, 409)

    def test_reject_unapproved_project_sources_and_unbind_revokes(self):
        pending = upload(
            self.c,
            self.a,
            "Приказ.txt",
            "Приказ: Тест-1".encode(),
            "organization",
            "company",
            "authority",
            confirm=False,
        )
        self.assertEqual(
            promote(self.c, self.a, pending, "organization", "company").status_code, 409
        )
        native = upload(
            self.c,
            self.a,
            "Договор.txt",
            "Договор: Макет".encode(),
            "project",
            "site",
            "contract",
        )
        self.assertEqual(
            promote(self.c, self.a, native, "knowledge", "rules").status_code, 400
        )
        d = upload(
            self.c,
            self.a,
            "Бланк карточки.txt",
            "Контакты: ВЫМЫШЛЕННЫЕ".encode(),
            "organization",
            "company",
            "card",
        )
        r = (
            promote(self.c, self.a, d, "organization", "company")
            .raise_for_status()
            .json()
        )
        key = (
            grant(self.c, self.b, r["id"], "company")
            .raise_for_status()
            .json()["granted"]
        )
        version = snapshot(self.c, self.b)["project"]["version"]
        self.c.delete(
            self.b + "/organization-bindings/company", params={"version": version}
        ).raise_for_status()
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").status_code, 404)
        version = snapshot(self.c, self.b)["project"]["version"]
        self.c.post(
            self.b + "/organization-bindings/company",
            json={"organization": self.org, "role": "Генподрядчик", "version": version},
        ).raise_for_status()
        self.assertEqual(self.c.get(self.b + "/docs/" + key + "/file").status_code, 404)
        new = (
            grant(self.c, self.b, r["id"], "company")
            .raise_for_status()
            .json()["granted"]
        )
        self.assertNotEqual(new, key)
        self.c.delete("/api/shared-library/" + r["id"]).raise_for_status()
        self.assertEqual(self.c.get(self.b + "/docs/" + new + "/file").status_code, 404)
