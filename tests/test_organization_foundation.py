"""Independent HTTP cases for persistent, explicitly linked organization identities."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "organizations.sqlite3")

from server.main import app
from server.storage import database, identity


def session():
    c = TestClient(app, client=("127.0.0.1", 50000))
    response = c.post("/api/session").raise_for_status().json()
    c.headers["Authorization"] = "Bearer " + response["token"]
    return c


def organization(c, name):
    return c.post("/api/organizations", json={"name": name}).raise_for_status().json()


def new_project(c):
    return (
        c.post(
            "/api/projects?own=company",
            json={
                "project": {"name": "Макет участка"},
                "blocks": [
                    {
                        "id": "company",
                        "type": "organization",
                        "name": "ООО Маяк",
                        "kind": "Генподрядчик",
                    },
                    {
                        "id": "other",
                        "type": "organization",
                        "name": "ООО Маяк",
                        "kind": "Заказчик",
                    },
                    {
                        "id": "site",
                        "type": "object",
                        "name": "ООО Маяк",
                        "kind": "Генподрядчик",
                    },
                    {
                        "id": "unknown",
                        "type": "organization",
                        "name": "ООО Маяк",
                        "kind": "Неизвестная роль",
                    },
                ],
            },
        )
        .raise_for_status()
        .json()
    )


class OrganizationFoundation(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = new_project(self.c)["project"]
        self.base = "/api/p/" + self.p["id"]
        self.binding = self.base + "/organization-bindings"

    def bind(self, org, block="company", role="Генподрядчик", version=None):
        return self.c.post(
            self.binding + "/" + block,
            json={
                "organization": org,
                "role": role,
                "version": self.p["version"] if version is None else version,
            },
        )

    def test_explicit_reuse_distinguishes_identical_names_and_survives_rename(self):
        a = organization(self.c, "ООО Маяк")
        b = organization(self.c, "ООО Маяк")
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(self.c.get(self.binding).json(), [])  # No matching by name.
        result = self.bind(a["id"]).raise_for_status().json()
        self.p = result["project"]
        self.assertEqual(result["organizationBindings"][0]["organization"], a["id"])
        self.assertEqual(len(result["organizationBindings"]), 1)
        second = new_project(self.c)
        self.assertEqual(second["organizationBindings"], [])
        second_base = "/api/p/" + second["project"]["id"]
        self.c.post(
            second_base + "/organization-bindings/company",
            json={
                "organization": a["id"],
                "role": "Генподрядчик",
                "version": second["project"]["version"],
            },
        ).raise_for_status()
        renamed = (
            self.c.patch(
                "/api/organizations/" + a["id"],
                json={"name": "ООО Полярный маяк", "version": a["version"]},
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(a["id"], renamed["id"])
        self.assertEqual(renamed["version"], a["version"] + 1)
        self.assertEqual(
            self.c.patch(
                "/api/organizations/" + a["id"],
                json={"name": "Устаревшая правка", "version": a["version"]},
            ).status_code,
            409,
        )
        # Fresh browser client with the same credential; data read back from SQLite.
        again = TestClient(app, client=("127.0.0.1", 50000))
        again.headers["Authorization"] = self.c.headers["Authorization"]
        for path in (self.binding, second_base + "/organization-bindings"):
            linked = again.get(path).raise_for_status().json()
            self.assertEqual(linked[0]["organization"], renamed["id"])
            self.assertEqual(linked[0]["name"], renamed["name"])
            self.assertEqual(linked[0]["role"], "Генподрядчик")
        self.assertEqual(
            again.get("/api/organizations/" + b["id"]).json()["name"], b["name"]
        )
        self.assertEqual(
            next(
                x
                for x in again.get("/api/workspace").json()["project"]["blocks"]
                if x["id"] == "company"
            )["name"],
            "ООО Маяк",
        )

    def test_owner_boundaries_and_database_constraints(self):
        a = organization(self.c, "ООО Маяк")
        other = session()
        b = organization(other, "ООО Маяк")
        self.assertEqual(
            {x["id"] for x in self.c.get("/api/organizations").json()}, {a["id"]}
        )
        self.assertEqual(other.get("/api/organizations/" + a["id"]).status_code, 404)
        self.assertEqual(
            other.patch(
                "/api/organizations/" + a["id"],
                json={"name": "Чужая правка", "version": 1},
            ).status_code,
            404,
        )
        self.assertEqual(other.get(self.binding).status_code, 404)
        self.assertEqual(
            other.post(
                self.binding + "/company",
                json={
                    "organization": b["id"],
                    "role": "Генподрядчик",
                    "version": self.p["version"],
                },
            ).status_code,
            404,
        )
        self.assertEqual(
            other.delete(
                self.binding + "/company", params={"version": self.p["version"]}
            ).status_code,
            404,
        )
        self.assertEqual(self.bind(b["id"]).status_code, 404)
        self.assertEqual(self.c.get(self.binding).json(), [])
        self.assertEqual(
            self.c.post(
                "/api/organizations",
                json={"id": b["id"], "name": "Подмена идентификатора"},
            ).status_code,
            422,
        )
        # Even a missing application predicate cannot create a cross-owner link.
        owner = identity(self.c.headers["Authorization"])
        with database() as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO project_organization_bindings(project,block,owner,organization,role) VALUES (?,?,?,?,?)",
                (self.p["id"], "company", owner, b["id"], "Генподрядчик"),
            )
        self.assertEqual(self.c.get(self.binding).json(), [])

    def test_roles_mutations_and_import_do_not_bypass_explicit_binding(self):
        a = organization(self.c, "ООО Маяк")
        b = organization(self.c, "ООО Маяк")
        self.assertEqual(self.bind(a["id"], block="site").status_code, 400)
        self.assertEqual(
            self.bind(a["id"], block="unknown", role="Неизвестная роль").status_code,
            400,
        )
        self.assertEqual(self.bind(a["id"], role="Заказчик").status_code, 409)
        self.assertEqual(
            self.bind(a["id"], version=self.p["version"] - 1).status_code, 409
        )
        self.p = self.bind(a["id"]).raise_for_status().json()["project"]
        self.assertEqual(self.bind(b["id"]).status_code, 409)
        card = next(x for x in self.p["blocks"] if x["id"] == "company")
        self.assertEqual(
            self.c.post(
                self.base + "/blocks", json={**card, "kind": "Заказчик"}
            ).status_code,
            409,
        )
        self.assertEqual(self.c.delete(self.base + "/blocks/company").status_code, 409)
        # Export/import carries a local card, not persistent access or identity.
        imported = self.c.post(
            "/api/projects",
            json={
                "project": {"name": "Другая схема"},
                "blocks": [{**card, "organization": a["id"]}],
            },
        )
        self.assertEqual(imported.status_code, 422)
        self.assertEqual(
            self.c.delete(
                self.binding + "/company", params={"version": self.p["version"] - 1}
            ).status_code,
            409,
        )
        response = (
            self.c.delete(
                self.binding + "/company", params={"version": self.p["version"]}
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(response["organizationBindings"], [])
        self.p = response["project"]
        self.p = (
            self.c.post(self.base + "/blocks", json={**card, "kind": "Заказчик"})
            .raise_for_status()
            .json()["project"]
        )
        self.assertEqual(self.bind(a["id"]).status_code, 409)
        self.assertEqual(
            self.bind(b["id"], role="Заказчик")
            .raise_for_status()
            .json()["organizationBindings"][0]["organization"],
            b["id"],
        )
