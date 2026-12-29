"""Provisional data remains advisory. Independent synthetic HTTP fixtures."""
import io
import unittest
from docx import Document
from test_shared_library import project, session, snapshot, upload


class DraftSuggestions(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Станция Бирюза")

    def raw(self, name, text, scope="project", block="site", kind="contract"):
        return upload(self.c, self.p, name, text.encode(), scope, block, kind, confirm=False)

    def draft(self, **overrides):
        return self.c.post(self.p + "/orders", json={
            "type": "offer", "query": "КП на замену изоляции", "template": "builtin",
            "partial": True, **overrides,
        }).raise_for_status().json()["project"]["drafts"][0]

    def test_native_contract_card_word_and_revision(self):
        contract = self.raw("Договор.txt", "Договор: Д-824\nОбъект: Станция Бирюза\nСумма: 100500")
        card = self.raw("Карточка организации.txt", "Генподрядчик: Фиктивный Маяк\nПодписант: Никто Николаевич", "organization", "company", "card")
        other = project(self.c, "Соседняя стройка")
        upload(self.c, other, "Договор.txt", "Договор: Д-ЧУЖОЙ\nОбъект: Соседняя стройка".encode(), "project", "site", "contract", confirm=False)
        d = self.draft()
        suggestions = d["provisionalSuggestions"]
        self.assertEqual(set(suggestions), {"Договор", "Объект", "Генподрядчик"}, d)
        self.assertEqual(suggestions["Договор"]["doc"], contract["id"])
        self.assertEqual(suggestions["Генподрядчик"]["doc"], card["id"])
        for key in suggestions:
            self.assertIsNone(d["fields"][key])
            self.assertIn(key, d["missing"])
        self.assertNotIn("⟦", d["body"])
        self.assertNotIn("Д-824", d["body"])
        url = self.p + "/orders/" + d["id"] + "/word"
        body = self.c.get(url).raise_for_status().content
        text = "\n".join(p.text for p in Document(io.BytesIO(body)).paragraphs)
        self.assertEqual(text.count("НЕ ПРОВЕРЕНО"),1)
        self.assertIn("Договор: Д-824 ·", text)
        self.assertIn("Объект: Станция Бирюза ·", text)
        self.assertIn("Генподрядчик: Фиктивный Маяк ·", text)
        self.assertNotIn("⟦", text)
        self.assertNotIn("100500", text)
        self.assertNotIn("Никто Николаевич", text)
        self.assertNotIn("Д-ЧУЖОЙ", text)
        self.assertEqual(self.c.get(self.p + "/docs/" + contract["id"]).json()["status"], "review")
        # Make the original order inactive so rejection cannot eagerly rebuild it.
        self.draft(query="КП на другую работу")
        self.c.post(self.p + "/docs/" + contract["id"] + "/review", json={
            "status":"rejected", "version":contract["revision"], "facts":[]
        }).raise_for_status()
        current = next(x for x in snapshot(self.c,self.p)["project"]["drafts"] if x["id"]==d["id"])
        self.assertNotIn("Договор",current["provisionalSuggestions"])
        self.assertEqual(self.c.get(url).status_code,409)

    def test_conflicting_contracts_and_confirmed_precedence(self):
        self.raw("Договор А.txt", "Договор: Д-100\nОбъект: Станция Бирюза")
        self.raw("Договор Б.txt", "Договор: Д-200\nОбъект: Станция Бирюза")
        d = self.draft()
        self.assertNotIn("Договор", d["provisionalSuggestions"])
        self.assertIsNone(d["fields"]["Договор"])
        upload(self.c, self.p, "Договор действующий.txt","Договор: Д-900\nОбъект: Станция Бирюза".encode(),
               "project","site","contract")
        d=self.draft()
        self.assertEqual(d["fields"]["Договор"]["value"],"Д-900")
        self.assertNotIn("Договор",d["provisionalSuggestions"])

    def test_no_appendix_without_partial(self):
        self.raw("Договор.txt","Договор: Д-828\nОбъект: Станция Бирюза")
        d=self.draft(partial=False)
        self.assertEqual(d["provisionalSuggestions"]["Договор"]["value"],"Д-828")
        raw=self.c.get(self.p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertNotIn("Д-828","\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs))

    def test_knowledge_requirement_only_for_exact_work_anchor(self):
        # New arbitrary document heading and explicit semantic field. The
        # confirmed journal is the factual work anchor, not a prior example.
        form = Document()
        form.add_paragraph("Лист контроля изоляции")
        form.add_paragraph("{{Работы}}")
        form.add_paragraph("{{Требуется}}")
        stream = io.BytesIO()
        form.save(stream)
        template = upload(self.c, self.p, "Лист контроля изоляции.docx", stream.getvalue(),
                          "organization", "company", "custom_form")
        upload(self.c, self.p, "Журнал объекта.txt", "Работы: Монтаж кабельных лотков".encode(),
               "project", "site", "journal")
        regulation = self.raw("Регламент лотков.txt", "Работы: Монтаж кабельных лотков\nТребуется: Контроль соединения Л-77",
                              "knowledge", "rules", "standard")
        self.raw("Регламент труб.txt", "Работы: Монтаж напорных труб\nТребуется: ЧУЖОЕ ТРЕБОВАНИЕ",
                 "knowledge", "rules", "standard")
        d = self.draft(type="custom", query="Составь Лист контроля изоляции на Монтаж кабельных лотков",
                       template=template["id"])
        self.assertIsNone(d["fields"]["Требуется"])
        self.assertEqual(d["provisionalSuggestions"]["Требуется"]["value"], "Контроль соединения Л-77")
        self.assertEqual(d["provisionalSuggestions"]["Требуется"]["doc"], regulation["id"])
        self.assertTrue(d["provisionalSuggestions"]["Требуется"]["provisional"])
        raw = self.c.get(self.p+"/orders/"+d["id"]+"/word").raise_for_status().content
        text = "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn("НЕ ПРОВЕРЕНО", text)
        self.assertIn("Контроль соединения Л-77", text)
        self.assertNotIn("ЧУЖОЕ ТРЕБОВАНИЕ", text)
