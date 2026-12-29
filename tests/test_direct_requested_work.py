"""Direct typed forms carry exact request subjects separately from source facts."""

import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from test_pending_typed_blank import aosr, word
from test_shared_library import project, session, upload


class DirectRequestedWork(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Станция Янтарь")

    def order(self, kind, query, form, **kwargs):
        return (
            self.c.post(
                self.p + "/orders",
                json={
                    "type": kind,
                    "query": query,
                    "template": form["id"],
                    "partial": True,
                    **kwargs,
                },
            )
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )

    def check_draft(self, draft, phrase, form):
        self.assertFalse(draft["blocked"], draft["warnings"])
        self.assertTrue(draft["artifact"], draft["warnings"])
        self.assertIsNone(draft["fields"]["Работы"])
        self.assertFalse(draft["values"]["Работы"])
        for key in ("Дата работ", "Материал", "Подписант", "Объём"):
            self.assertIsNone(draft["fields"].get(key), key)
        plan = draft["mappedPlan"]
        self.assertTrue(plan["direct"], plan)
        self.assertEqual(plan["context"][0]["basisType"], "request")
        self.assertEqual(plan["context"][0]["doc"], "request")
        self.assertEqual(plan["context"][0]["value"], phrase)
        self.assertEqual(plan["context"][0]["references"], [])
        self.assertEqual(plan["slots"]["Работы"]["value"], "По поручению: " + phrase)
        p = self.p + "/orders/" + draft["id"]
        raw = self.c.get(p + "/word").raise_for_status().content
        lines = [p.text for p in Document(io.BytesIO(raw)).paragraphs]
        self.assertTrue(any("По поручению: " + phrase in line for line in lines), lines)
        self.assertIn("Предмет поручения: " + phrase, lines)
        self.assertIn(
            "Фактическое выполнение, объём, даты и подписи не подтверждены поручением.",
            lines,
        )
        with ZipFile(
            io.BytesIO(self.c.get(p + "/package").raise_for_status().content)
        ) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["mappedPlan"], plan)
            self.assertEqual(z.read("draft.docx"), raw)
            self.assertIn(form["id"], manifest["sources"])
        return p

    def test_aosr_exact_subject_and_revocation(self):
        form = upload(
            self.c,
            self.p,
            "Собственная АОСР.docx",
            aosr(),
            "organization",
            "company",
            "aosr_form",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж стальной опоры", form)
        loc = self.check_draft(d, "монтаж стальной опоры", form)
        original = self.c.get(self.p + "/docs/" + form["id"]).raise_for_status().json()
        self.c.post(
            self.p + "/docs/" + form["id"] + "/review",
            json={"status": "rejected", "version": original["revision"], "facts": []},
        ).raise_for_status()
        self.assertEqual(self.c.get(loc + "/word").status_code, 409)
        self.assertEqual(self.c.get(loc + "/package").status_code, 409)

    def test_different_direct_support_act_with_exact_request(self):
        form = upload(
            self.c,
            self.p,
            "Монтажный акт.docx",
            word(
                "Акт монтажа опоры",
                "1. Наименование работ: {{Работы}}",
                "Дата работ: {{Дата работ}}",
                "Объём: {{Объём}}",
                "Подписант: {{Подписант}}",
            ),
            "organization",
            "company",
            "act_form",
        )
        d = self.order("act", "Подготовь акт на установку опоры №17", form)
        self.check_draft(d, "установку опоры №17", form)

    def test_conflict_or_ambiguous_request_not_autofilled(self):
        form = upload(
            self.c,
            self.p,
            "Мой бланк.docx",
            aosr(),
            "organization",
            "company",
            "aosr_form",
        )
        for query in (
            "Подготовь АОСР",
            "Подготовь акт",
            "Подготовь АОСР на монтаж и демонтаж опоры",
            "Подготовь АОСР на монтаж + демонтаж опоры",
            "Подготовь АОСР на монтаж опоры или прокладку кабеля",
            "Подготовь АОСР на монтаж опоры, укажи выполнение",
        ):
            with self.subTest(query=query):
                d = self.order("aosr", query, form)
                self.assertFalse(d["mappedPlan"], d["mappedPlan"])
                self.assertIsNone(d["fields"]["Работы"])
        d = self.order(
            "aosr",
            "Подготовь АОСР на монтаж стальной опоры по объекту Лунная долина",
            form,
            block="site",
        )
        self.assertTrue(d["blocked"], d)
        self.assertFalse(d["mappedPlan"])

    def test_multi_slot_or_secondary_caption_do_not_receive_request(self):
        form = upload(
            self.c,
            self.p,
            "Многопольный акт.docx",
            word(
                "Акт освидетельствования скрытых работ",
                "Работы: {{Работы}}",
                "Разрешены последующие работы: {{Работы}}",
                "Дата работ: {{Дата работ}}",
            ),
            "organization",
            "company",
            "aosr_form",
        )
        d = self.order("aosr", "Подготовь АОСР на прокладку медного кабеля", form)
        self.assertFalse(d["mappedPlan"].get("slots"))
        self.assertIsNone(d["fields"]["Работы"])
        self.assertNotIn("По поручению:", d["body"])

    def test_new_confirmed_journal_invalidates_request_only_basis(self):
        form = upload(
            self.c,
            self.p,
            "Акт формы.docx",
            aosr(),
            "organization",
            "company",
            "aosr_form",
        )
        query = "Подготовь АОСР на монтаж стальной опоры"
        first = self.order("aosr", query, form)
        first_path = self.check_draft(first, "монтаж стальной опоры", form)
        journal = upload(
            self.c,
            self.p,
            "Журнал.txt",
            "Работы: Монтаж стальной опоры\nДата работ: 17.06.2026\nМатериал: Сталь".encode(),
            "project",
            "site",
            "journal",
        )
        stale = self.c.get(first_path + "/word")
        # Reading the order can rebuild the artifact; it must never reissue
        # the request-only contents as the current proof.
        if stale.status_code == 200:
            updated = [p.text for p in Document(io.BytesIO(stale.content)).paragraphs]
            self.assertIn("Работы: Монтаж стальной опоры", updated)
            self.assertNotIn("Предмет поручения: монтаж стальной опоры", updated)
        else:
            self.assertEqual(stale.status_code, 409)
        confirmed = self.order("aosr", query, form)
        self.assertNotEqual(confirmed["basis"], first["basis"])
        self.assertFalse(confirmed["mappedPlan"])
        self.assertEqual(confirmed["fields"]["Работы"]["doc"], journal["id"])
        self.assertEqual(confirmed["fields"]["Дата работ"]["value"], "17.06.2026")
        loc = self.p + "/orders/" + confirmed["id"]
        raw = self.c.get(loc + "/word").raise_for_status().content
        lines = [p.text for p in Document(io.BytesIO(raw)).paragraphs]
        self.assertIn("Работы: Монтаж стальной опоры", lines)
        self.assertNotIn("Предмет поручения: монтаж стальной опоры", lines)


if __name__ == "__main__":
    unittest.main()
