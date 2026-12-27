"""Typed plan tests: fake planner, NOT a live LLM. Real synthetic file intake."""

import json
import os
import secrets
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "planner.sqlite")
from server.main import app
from server.storage import database, project
from server.evidence import Evidence
from server.planner import (
    ContractError, FieldSpec, Selector, StaleContext, execute, prepare, parse_plan,
)


def fake_plan(cat, operation):
    return json.dumps({
        "version": 1, "operation": operation,
        "targets": [
            {"field": f["field"], "anchors": f["anchors"],
             "evidence": [c["handle"] for c in f["evidence"]]}
            for f in cat.public()["fields"]
        ] if operation != "clarify" else [],
    })


class PlannerContract(unittest.TestCase):
    def setUp(self):
        for path in ("server.providers.ask", "server.providers.remote", "socket.getaddrinfo"):
            stub = self.enterContext(patch(path, side_effect=AssertionError(path)))
            self.addCleanup(stub.assert_not_called)
        self.c = TestClient(app, client=("127.0.0.1", 50000))
        token = self.c.post("/api/session").raise_for_status().json()["token"]
        self.c.headers["Authorization"] = "Bearer " + token
        self.owner = sha256(token.encode()).hexdigest()
        self.new()
        self.work = "Монтаж вентиляционного короба " + secrets.token_hex(3)

    def new(self):
        model = {
            "project": {"name": "Учебный стенд " + secrets.token_hex(4)},
            "blocks": [
                {"id": "site", "type": "object", "name": "Участок"},
                {"id": "org", "type": "organization", "kind": "Генподрядчик", "name": "Макет"},
                {"id": "rules", "type": "knowledge", "name": "Нормы"},
            ],
            "links": [{"from": "site", "to": "org", "relation": "генподряд"}],
        }
        self.pid = self.c.post("/api/projects?own=org", json=model).raise_for_status().json()["project"]["id"]

    def upload(self, name, text, scope="project"):
        base = "/api/p/" + self.pid
        response = self.c.post(
            base + "/upload", files={"file": (name, text)},
            params={"scope": scope, "block": {"project": "site", "organization": "org", "knowledge": "rules"}[scope]},
        ).raise_for_status().json()
        addr = base + "/docs/" + response["uploaded"]
        doc = self.c.get(addr).raise_for_status().json()
        self.c.post(addr + "/review", json={
            "status": "confirmed", "version": doc["revision"],
            "facts": [{"key": f["key"], "ref": f["ref"], "value": f["value"], "state": "confirmed"}
                      for f in doc["facts"]],
        }).raise_for_status()
        return self.c.get(addr).raise_for_status().json()

    def graph(self, query, view=None):
        if view is None:
            with database() as con:
                view = project(con, self.owner, self.pid)
        return Evidence(view, query, block="site", organization="org")

    def spec(self, query, anchor, key, scope, kind, *, qty=False):
        offset = query.index(anchor)
        return FieldSpec(
            anchor, key, ((offset, offset + len(anchor)),), (scope,), (kind,),
            (Selector("Работы", self.work),), "quantity" if qty else "text",
        )

    def finish(self, cat, raw, graph=None):
        return execute(cat, raw, fresh_graph=graph or self.graph(cat.query), principal=self.owner)

    def make_catalogue(self, query, specs, view=None):
        return prepare(self.graph(query, view), principal=self.owner, query=query, specs=tuple(specs))

    def test_holdout_lookup_three_scopes_with_conflict_and_missing(self):
        batch = "М-" + secrets.token_hex(5)
        cert = "К-" + secrets.token_hex(5)
        rule = "Контроль герметичности " + secrets.token_hex(5)
        journal = self.upload("Журнал.csv", f"Работы;Партия\n{self.work};{batch}\n")
        certificate = self.upload("Паспорт качества.txt", f"Работы: {self.work}\nСертификат: {cert}", "organization")
        standard = self.upload("Регламент.txt", f"Работы: {self.work}\nТребуется: {rule}", "knowledge")
        self.upload("Сертификат соседнего оборудования.txt",
                    f"Работы: {self.work}-99\nСертификат: СОСЕДНИЙ", "organization")
        query = "Уточни партия, паспорт, требование и протокол для выбранной работы"
        specs = [
            self.spec(query, "партия", "Партия", "project", "journal"),
            self.spec(query, "паспорт", "Сертификат", "organization", "certificate"),
            self.spec(query, "требование", "Требуется", "knowledge", "standard"),
            self.spec(query, "протокол", "Протокол", "project", "protocol"),
        ]
        cat = self.make_catalogue(query, specs)
        public = json.dumps(cat.public(), ensure_ascii=False)
        for hidden in (batch, cert, rule, self.owner, journal["id"], certificate["id"]):
            self.assertNotIn(hidden, public)
        result = self.finish(cat, fake_plan(cat, "lookup"))
        self.assertIn("без языковой модели", result["method"])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual([f["value"] for f in result["fields"]], [batch, cert, rule, None])
        for field, doc in zip(result["fields"], [journal, certificate, standard]):
            self.assertEqual({s["doc"] for s in field["sources"]}, {doc["id"]})
            self.assertTrue(all(s["revision"] == doc["revision"] and s["ref"] and s["digest"]
                                for s in field["sources"]))
            self.assertTrue(all(s["original"] for s in field["sources"]))
        self.assertEqual(result["fields"][-1]["sources"], [])
        self.assertNotIn("СОСЕДНИЙ", str(result))
        omitted = json.loads(fake_plan(cat, "lookup"))
        omitted["targets"].pop()
        with self.assertRaises(ContractError):
            self.finish(cat, json.dumps(omitted))
        conflict = "К-" + secrets.token_hex(5)
        self.upload("Сертификат2.txt", f"Работы: {self.work}\nСертификат: {conflict}", "organization")
        with self.assertRaises(StaleContext):
            self.finish(cat, fake_plan(cat, "lookup"))
        cat = self.make_catalogue(query, specs)
        result = self.finish(cat, fake_plan(cat, "lookup"))
        self.assertEqual(result["fields"][1]["status"], "conflicting")
        self.assertIsNone(result["fields"][1]["value"])
        values = {s["value"] for s in result["fields"][1]["sources"] if s["key"] == "Сертификат"}
        self.assertEqual(values, {cert, conflict})
        forged = json.loads(fake_plan(cat, "lookup"))
        forged["targets"][1]["evidence"].pop()
        with self.assertRaises(ContractError):
            self.finish(cat, json.dumps(forged))
        forged["targets"][1]["evidence"] = []
        self.assertEqual(self.finish(cat, json.dumps(forged))["fields"][1]["status"], "conflicting")

    def test_holdout_compare_and_revision_mismatch(self):
        planned = 200 + secrets.randbelow(100)
        actual = planned - 1 - secrets.randbelow(20)
        design = self.upload("Рабочая документация.txt", f"Работы: {self.work}\nОбъём: {planned}\nЕдиница: м")
        job = self.upload("Журнал.txt", f"Работы: {self.work}\nОбъём: {actual}\nЕдиница: м")
        query = "Сопоставь проектные и фактические объёмы"
        specs = [
            self.spec(query, "проектные", "Объём", "project", "design", qty=True),
            self.spec(query, "фактические", "Объём", "project", "journal", qty=True),
        ]
        cat = self.make_catalogue(query, specs)
        result = self.finish(cat, fake_plan(cat, "compare"))
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["comparison"]["direction"], "right_minus_left")
        self.assertEqual(result["comparison"]["difference"], str(actual - planned))
        self.assertEqual(result["comparison"]["unit"], "м")
        reversed_plan = json.loads(fake_plan(cat, "compare"))
        reversed_plan["targets"].reverse()
        with self.assertRaises(ContractError):
            self.finish(cat, json.dumps(reversed_plan))
        for field, doc in zip(result["fields"], [design, job]):
            self.assertEqual({s["doc"] for s in field["sources"]}, {doc["id"]})
            self.assertEqual({s["key"] for s in field["sources"]}, {"Работы", "Объём", "Единица"})
        self.upload("Журнал2.txt", f"Работы: {self.work}\nОбъём: {actual}\nЕдиница: шт")
        with self.assertRaises(StaleContext):
            self.finish(cat, fake_plan(cat, "compare"))
        cat = self.make_catalogue(query, specs)
        result = self.finish(cat, fake_plan(cat, "compare"))
        self.assertIsNone(result["comparison"])
        self.assertEqual(result["fields"][1]["status"], "conflicting")
        self.assertEqual(result["status"], "incomplete")

    def test_model_output_and_candidate_forgery_rejected(self):
        self.upload("Рабочая документация.txt", f"Работы: {self.work}\nОбъём: 48\nЕдиница: м")
        query = "Какой проектный объём?"
        spec = self.spec(query, "проектный", "Объём", "project", "design", qty=True)
        cat = self.make_catalogue(query, [spec])
        good = json.loads(fake_plan(cat, "lookup"))
        for key, value in [
            ("operation", "draft"), ("operation", ["lookup", "compare"]), ("operation", "shell"),
            ("sql", "SELECT * FROM files"), ("url", "https://example.invalid"),
            ("actions", ["lookup", "send"]), ("version", True), ("answer", "48"),
        ]:
            b = deepcopy(good)
            b[key] = value
            with self.subTest(b=b), self.assertRaises(ContractError):
                self.finish(cat, json.dumps(b))
        for key, value in [
            ("field", "0" * 32), ("evidence", ["0" * 32]), ("value", "48"),
            ("anchors", [{"start": False, "end": 12}]),
            ("anchors", [{"start": 0, "end": 600}]),
            ("anchors", [{"start": 0, "end": 1}]), ("query", "other project"),
        ]:
            b = deepcopy(good)
            b["targets"][0][key] = value
            with self.subTest(b=b), self.assertRaises(ContractError):
                self.finish(cat, json.dumps(b))
        for raw in ('{"version":1,"version":1,"operation":"clarify","targets":[]}',
                    'null', '{"version":NaN}', ' ' * 20_000, '\ud800'):
            with self.assertRaises(ContractError):
                parse_plan(raw)
        repeat = deepcopy(good)
        repeat["targets"].append(deepcopy(repeat["targets"][0]))
        with self.assertRaises(ContractError):
            self.finish(cat, json.dumps(repeat))
        with self.assertRaises(StaleContext):
            execute(cat, json.dumps(good), fresh_graph=self.graph(query), principal="another-session")
        old_pid = self.pid
        self.new()
        self.upload("Рабочая документация.txt", f"Работы: {self.work}\nОбъём: 999\nЕдиница: м")
        other = self.make_catalogue(query, [spec])
        self.pid = old_pid
        with self.assertRaises(ContractError):
            self.finish(cat, fake_plan(other, "lookup"))
        with patch("server.planner.time.monotonic", return_value=cat.expires + 1):
            with self.assertRaises(StaleContext):
                self.finish(cat, json.dumps(good))

    def test_shared_projection_cites_grant_and_revalidates_revocation(self):
        self.upload("Регламент.txt", f"Работы: {self.work}\nТребуется: Контроль", "knowledge")
        with database() as con:
            view = project(con, self.owner, self.pid)
        # Simulates existing read-only resolver projection, NOT actual grant creation.
        grant, revision = secrets.token_hex(12), secrets.token_hex(12)
        d = view["docs"][0]
        original_id = d["id"]
        d.update(id=grant, revision=revision, shared=True, libraryRevision=revision,
                 sourceProject="private-origin", sourceDoc=original_id, sourceRevision=d["revision"])
        query = "Какое требование?"
        spec = self.spec(query, "требование", "Требуется", "knowledge", "standard")
        cat = self.make_catalogue(query, [spec], view)
        result = self.finish(cat, fake_plan(cat, "lookup"), self.graph(query, view))
        self.assertEqual(result["fields"][0]["value"], "Контроль")
        for cite in result["fields"][0]["sources"]:
            self.assertEqual(cite["doc"], grant)
            self.assertEqual(cite["grant"], grant)
            self.assertEqual(cite["revision"], revision)
            self.assertEqual(cite["libraryRevision"], revision)
            self.assertNotIn("sourceProject", cite)
            self.assertNotIn("sourceDoc", cite)
        revoked = deepcopy(view)
        revoked["docs"] = []
        with self.assertRaises(StaleContext):
            self.finish(cat, fake_plan(cat, "lookup"), self.graph(query, revoked))
