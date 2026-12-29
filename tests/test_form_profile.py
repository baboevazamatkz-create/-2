"""Two unrelated profiled DOCX holdouts through public HTTP; synthetic only."""
import json
import secrets
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from test_shared_library import session, project, upload, promote, grant, snapshot


def word(title, labels, footer=None):
    doc = Document()
    doc.add_heading(title, 1)
    table = doc.add_table(rows=0, cols=2)
    for label in labels:
        row = table.add_row().cells
        row[0].text = label
        row[1].text = "{{" + label + "}}"
    if footer:
        doc.add_paragraph(footer)
    raw = BytesIO()
    doc.save(raw)
    return raw.getvalue()


def body(raw):
    doc = Document(BytesIO(raw))
    return "\n".join([p.text for p in doc.paragraphs] +
                      [c.text for t in doc.tables for r in t.rows for c in r.cells])


class FormProfile(unittest.TestCase):
    def setUp(self):
        for path in ("server.providers.ask", "server.providers.remote", "socket.getaddrinfo"):
            stub = self.enterContext(patch(path, side_effect=AssertionError(path)))
            self.addCleanup(stub.assert_not_called)
        self.c = session()
        self.nonce = secrets.token_hex(4)

    def approve(self, p, doc, purpose, kind, rules, *, anchor_role=None):
        data = {
            "version": doc["revision"], "projectVersion": snapshot(self.c, p)["project"]["version"],
            "purpose": purpose,
            "anchor": {"role": anchor_role or purpose, "scope": "knowledge" if purpose == "normative" else "project",
                       "kind": kind, "key": "Работы"},
            "slots": [],
        }
        for slot in doc["slots"]:
            role, scope, source_kind = rules[slot["key"] or slot["label"]]
            data["slots"].append({"slot": slot["id"], "role": role, "scope": scope, "kind": source_kind})
        res = self.c.post(p + "/docs/" + doc["id"] + "/form-profile", json=data)
        return res

    def native(self, p, doc):
        return self.c.get(p + "/docs/" + doc["id"]).raise_for_status().json()

    def draft(self, p, q):
        res = self.c.post(p + "/command", json={"query": q, "automatic": True}).raise_for_status().json()
        self.assertEqual(res["result"]["kind"], "draft", res["result"])
        return next(d for d in res["project"]["drafts"] if d["id"] == res["result"]["draft"])

    def download(self, p, draft):
        self.assertEqual(draft["stage"], "verified", (draft["warnings"], draft.get("failure"), draft["fields"]))
        return self.c.get(p + "/orders/" + draft["id"] + "/word").raise_for_status().content

    def test_planned_memo_without_journal_and_manual_unknown_slot(self):
        title = "Стенд " + self.nonce
        p = project(self.c, title)
        work = "Установка фильтров Ф-" + self.nonce
        qty = 20 + secrets.randbelow(100)
        amount = str(qty * 173) + " руб."
        contract_total = "98765432 руб."
        customer = "Заказчик З-" + self.nonce
        estimate = upload(self.c, p, "Смета.csv",
                          f"Работы;Объём;Единица;Сумма\n{work};{qty};шт;{amount}\n",
                          "project", "site", "estimate")
        contract = upload(self.c, p, "Договор.txt",
                          f"Договор: Д-{self.nonce}\nОбъект: {title}\nЗаказчик: {customer}\nСумма: {contract_total}",
                          "project", "site", "contract")
        labels = ["Работы", "Объём", "Единица", "Сумма", "Заказчик", "Номер помещения"]
        template = upload(self.c, p, "Записка.docx", word("Служебная записка", labels),
                          "knowledge", "rules", "custom_form")
        planned = ("planned", "project", "estimate")
        rules = {k: planned for k in labels[:4]}
        rules.update({"Заказчик": ("contract_party", "project", "contract"),
                      "Номер помещения": ("manual", None, None)})
        # A wrong meaning cannot turn contract total into estimated work quantity.
        wrong = dict(rules, **{"Объём": ("contract_total", "project", "contract")})
        self.assertGreaterEqual(self.approve(p, template, "planned", "estimate", wrong).status_code, 400)
        approved = self.approve(p, template, "planned", "estimate", rules)
        self.assertEqual(approved.status_code, 200, approved.text[:400])
        profile_doc = self.native(p, template)
        self.assertNotEqual(profile_doc["revision"], template["revision"])
        self.assertEqual(profile_doc["formProfile"]["revision"], profile_doc["revision"])
        self.assertEqual(self.approve(p, template, "planned", "estimate", rules).status_code, 409)
        d = self.draft(p, "Создай служебную записку для установки фильтров Ф-" + self.nonce + " с пропусками")
        raw = self.download(p, d)
        self.assertEqual(d["profilePurpose"], "planned")
        self.assertEqual(set(d["missing"]), {"Номер помещения"})
        self.assertEqual(d["fields"]["Сумма"]["value"], amount)
        self.assertEqual(d["fields"]["Сумма"]["doc"], estimate["id"])
        self.assertEqual(d["fields"]["Объём"]["doc"], estimate["id"])
        self.assertEqual(d["fields"]["Заказчик"]["doc"], contract["id"])
        self.assertNotIn(contract_total, body(raw))
        self.assertNotIn("⟦Номер помещения⟧", body(raw))
        for value in (work, str(qty), amount, customer):
            self.assertIn(value, body(raw))
        self.assertEqual(len(Document(BytesIO(raw)).tables), 1)
        package = self.c.get(p + "/orders/" + d["id"] + "/package").raise_for_status().content
        with ZipFile(BytesIO(package)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["profilePurpose"], "planned")
            self.assertEqual(manifest["fields"]["Сумма"]["doc"], estimate["id"])
            self.assertEqual(manifest["fields"]["Заказчик"]["doc"], contract["id"])
            self.assertIn(estimate["id"], manifest["sources"])
            self.assertEqual(z.read("draft.docx"), raw)

    def test_actual_form_ignores_plan_and_conflicting_journal_blocks(self):
        p = project(self.c, "Учебный стенд " + self.nonce)
        work = "Проверка привода П-" + self.nonce
        planned_qty, actual_qty = 90, 37
        upload(self.c, p, "Смета.csv", f"Работы;Объём;Единица\n{work};{planned_qty};шт\n",
               "project", "site", "estimate")
        journal = upload(self.c, p, "Журнал.txt",
                         f"Работы: {work}\nОбъём: {actual_qty}\nЕдиница: шт\nДата работ: 15.04.2026",
                         "project", "site", "journal")
        labels = ["Работы", "Объём", "Единица", "Дата работ"]
        template = upload(self.c, p, "Фиксация.docx", word("Лист фиксации", labels),
                          "knowledge", "rules", "custom_form")
        rules = {k: ("actual", "project", "journal") for k in labels}
        res = self.approve(p, template, "actual", "journal", rules)
        self.assertEqual(res.status_code, 200, res.text[:400])
        query = "Оформи лист фиксации для проверки привода П-" + self.nonce
        d = self.draft(p, query)
        self.assertEqual(d["profilePurpose"], "actual")
        raw = self.download(p, d)
        self.assertEqual(d["fields"]["Объём"]["value"], str(actual_qty))
        self.assertEqual(d["fields"]["Дата работ"]["doc"], journal["id"])
        self.assertIn("15.04.2026", body(raw))
        self.assertNotIn(str(planned_qty), [
            cell.text for table in Document(BytesIO(raw)).tables
            for row in table.rows for cell in row.cells
        ])
        second = upload(self.c, p, "Журнал2.txt",
                        f"Работы: {work}\nОбъём: 41\nЕдиница: шт\nДата работ: 15.04.2026",
                        "project", "site", "journal")
        blocked = self.draft(p, query)
        self.assertTrue(blocked["blocked"])
        self.assertFalse(blocked["artifact"])
        self.assertGreaterEqual(self.c.get(p + "/orders/" + d["id"] + "/word").status_code, 400)
        choice = self.c.post(p + "/orders?key=" + d["id"], json={
            "type": "custom", "query": query, "block": "site", "organization": "company",
            "template": template["id"], "record": blocked["activeRecord"] or d["activeRecord"],
            "partial": True,
        }).raise_for_status().json()["project"]["drafts"]
        selected = next(x for x in choice if x["id"] == d["id"])
        self.assertTrue(selected["blocked"])
        self.assertFalse(selected["artifact"])
        self.assertTrue(any(f["doc"] == second["id"] for f in selected["values"]["Объём"]))

    def test_profile_volume_unit_pair_is_same_physical_record(self):
        # Same document and revision are insufficient: two CSV rows may
        # describe the same named work. Explicit mixed choices must not be
        # ignored even when the textual quantities and units happen to agree.
        for pair_values in ((("37", "м"), ("37", "м")), (("19", "м"), ("23", "шт"))):
            with self.subTest(pair_values=pair_values):
                p = project(self.c, "Проверка связи " + secrets.token_hex(4))
                work = "Устройство настила Н-" + secrets.token_hex(4)
                estimate = upload(
                    self.c, p, "Ведомость.csv",
                    "Работы;Объём;Единица\n" + "\n".join(
                        f"{work};{qty};{unit}" for qty, unit in pair_values
                    ) + "\n",
                    "project", "site", "estimate",
                )
                labels = ["Работы", "Объём", "Единица"]
                template = upload(
                    self.c, p, "Потребность.docx", word("Лист потребности", labels),
                    "knowledge", "rules", "custom_form",
                )
                rules = {k: ("planned", "project", "estimate") for k in labels}
                approved = self.approve(p, template, "planned", "estimate", rules)
                self.assertEqual(approved.status_code, 200, approved.text[:300])
                q = "Создай лист потребности для " + work
                ambiguous = self.draft(p, q)
                self.assertTrue(ambiguous["blocked"])
                self.assertEqual(len(ambiguous["records"]), 2)
                record_a, record_b = (r["id"] for r in ambiguous["records"])

                def update(selections):
                    response = self.c.post(
                        p + "/orders?key=" + ambiguous["id"],
                        json={
                            "type": "custom", "query": q,
                            "block": ambiguous["block"], "organization": ambiguous["organization"],
                            "template": template["id"], "record": record_a,
                            "selections": selections, "partial": True,
                        },
                    ).raise_for_status().json()
                    return next(d for d in response["project"]["drafts"]
                                if d["id"] == ambiguous["id"])

                selected = update({})
                opts = selected["values"]
                quantity_a = next(f for f in opts["Объём"] if f["record"] == record_a)
                unit_a = next(f for f in opts["Единица"] if f["record"] == record_a)
                unit_b = next(f for f in opts["Единица"] if f["record"] == record_b)
                self.assertEqual(quantity_a["doc"], estimate["id"])
                self.assertEqual(quantity_a["doc"], unit_b["doc"])
                self.assertEqual(quantity_a["revision"], unit_b["revision"])
                self.assertNotEqual(quantity_a["record"], unit_b["record"])
                if pair_values[0] == pair_values[1]:
                    # A coherent explicit pair is usable, including when
                    # identical corroborating rows exist.
                    coherent = update({"Объём": quantity_a["id"], "Единица": unit_a["id"]})
                    self.download(p, coherent)
                    for key in ("doc", "revision", "record"):
                        self.assertEqual(coherent["fields"]["Объём"][key], coherent["fields"]["Единица"][key])
                else:
                    self.assertTrue(selected["blocked"])
                mixed = update({"Объём": quantity_a["id"], "Единица": unit_b["id"]})
                self.assertTrue(mixed["blocked"])
                self.assertIsNone(mixed["fields"]["Объём"])
                self.assertIsNone(mixed["fields"]["Единица"])
                self.assertFalse(mixed["artifact"])
                self.assertIn("одной записью", " ".join(mixed["conflicts"]))
                self.assertGreaterEqual(
                    self.c.get(p + "/orders/" + mixed["id"] + "/word").status_code, 400
                )

    def test_shared_profile_revoked_and_ambiguous_forms(self):
        origin = project(self.c, "Библиотека " + self.nonce)
        target = project(self.c, "Получатель " + self.nonce)
        labels = ["Работы", "Объём", "Единица"]
        rules = {k: ("planned", "project", "estimate") for k in labels}
        template = upload(self.c, origin, "Бланк ведомости.docx", word("Карта потребности", labels),
                          "knowledge", "rules", "custom_form")
        res = self.approve(origin, template, "planned", "estimate", rules)
        self.assertEqual(res.status_code, 200, res.text[:400])
        template = self.native(origin, template)
        revision = promote(self.c, origin, template, "knowledge", "rules").raise_for_status().json()["id"]
        link = grant(self.c, target, revision, "rules").raise_for_status().json()["granted"]
        work = "Монтаж ограждения О-" + self.nonce
        upload(self.c, target, "Смета.csv", f"Работы;Объём;Единица\n{work};19;м\n",
               "project", "site", "estimate")
        query = "Составь карту потребности для монтажа ограждения О-" + self.nonce
        d = self.draft(target, query)
        self.assertEqual(d["activeTemplate"], link)
        self.assertEqual(d["profilePurpose"], "planned")
        self.assertIn(work, body(self.download(target, d)))
        # Profile re-approval creates a new semantic edition; prior grants
        # become unusable even before an explicit DELETE of the old edition.
        self.assertEqual(self.approve(origin, template, "planned", "estimate", rules).status_code, 200)
        self.assertGreaterEqual(self.c.get(target + "/orders/" + d["id"] + "/word").status_code, 400)
        self.c.delete("/api/shared-library/" + revision).raise_for_status()
        self.assertGreaterEqual(self.c.get(target + "/orders/" + d["id"] + "/word").status_code, 400)
        for n in (1, 2):
            local = upload(self.c, target, f"Карта{n}.docx", word("Карта потребности", labels, str(n)),
                           "knowledge", "rules", "custom_form")
            res = self.approve(target, local, "planned", "estimate", rules)
            self.assertEqual(res.status_code, 200, res.text[:300])
        result = self.draft(target, query + " с пропусками")
        self.assertTrue(result["blocked"])
        self.assertFalse(result["artifact"])
        self.assertIn("несколько", " ".join(result["warnings"]))
        expired = upload(self.c, origin, "Просроченная.docx",
                         word("Карта контроля", labels, "Действует до: 01.01.2000"),
                         "knowledge", "rules", "custom_form")
        self.assertGreaterEqual(self.approve(origin, expired, "planned", "estimate", rules).status_code, 400)
