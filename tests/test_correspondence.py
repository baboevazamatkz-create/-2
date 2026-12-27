"""Unseen outgoing correspondence uses actual verified stationery and explicit text."""

import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from test_shared_library import grant, project, promote, session, snapshot, upload


def stationery():
    d = Document()
    d.sections[0].header.paragraphs[0].text = "Фирменный колонтитул СИНТЕТИКА-42"
    d.add_paragraph("Исходящая корреспонденция")
    d.add_paragraph("{{Текст письма}}")
    d.add_paragraph("Подпись: {{Подписант}}")
    d.add_table(rows=1, cols=1).cell(0, 0).text = "Уникальный элемент формы"
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


class Correspondence(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.org = (
            self.c.post("/api/organizations", json={"name": "Фиктивный Маяк"})
            .raise_for_status()
            .json()["id"]
        )
        self.a = project(self.c, "Источник канцелярии", self.org)
        self.b = project(self.c, "Стенд канцелярии", self.org)
        self.raw = stationery()
        self.form = upload(
            self.c,
            self.a,
            "Универсальный бланк.docx",
            self.raw,
            "organization",
            "company",
            "letter_form",
        )
        self.rev = (
            promote(self.c, self.a, self.form, "organization", "company")
            .raise_for_status()
            .json()["id"]
        )
        self.link = (
            grant(self.c, self.b, self.rev, "company")
            .raise_for_status()
            .json()["granted"]
        )
        self.query = (
            "Составь письмо заказчику о недостающих пропусках монтажной бригады"
        )
        self.user_text = "Просим организовать оформление пропусков для монтажной бригады.\nСписок работников передадим отдельно."

    def create(self, path):
        result = (
            self.c.post(
                path + "/command", json={"query": self.query, "automatic": True}
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(result["result"]["intent"], "correspondence", result["result"])
        d = next(
            x
            for x in result["project"]["drafts"]
            if x["id"] == result["result"]["draft"]
        )
        self.assertEqual(d["stage"], "blocked", d)
        self.assertFalse(d["artifact"])
        return d

    def update(self, path, d, text, **kwargs):
        payload = {
            "type": "correspondence",
            "query": self.query,
            "template": d["activeTemplate"],
            "templateRevision": d["templates"][0]["revision"],
            "correspondenceText": text,
            "partial": True,
            **kwargs,
        }
        return self.c.post(
            path + "/orders",
            params={
                "key": d["id"],
                "version": snapshot(self.c, path)["project"]["version"],
            },
            json=payload,
        )

    def test_shared_stationery_real_word_manifest_and_revoke(self):
        d = self.create(self.b)
        self.assertEqual(d["activeTemplate"], self.link)
        url = self.b + "/orders/" + d["id"]
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.update(self.b, d, "{{Подписант}}").status_code, 400)
        self.assertEqual(
            self.update(self.b, d, self.user_text, authority="fake").status_code, 400
        )
        self.assertEqual(
            self.update(self.b, d, self.user_text, template="builtin")
            .raise_for_status()
            .json()["project"]["drafts"][0]["stage"],
            "blocked",
        )
        d = (
            self.update(self.b, d, self.user_text)
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        self.assertEqual(d["stage"], "verified", (d["warnings"], d.get("failure")))
        self.assertEqual(d["activeTemplate"], self.link)
        self.assertEqual(d["fields"]["Текст письма"]["doc"], "request")
        self.assertIsNone(d["fields"]["Подписант"])
        raw = self.c.get(url + "/word").raise_for_status().content
        word = Document(io.BytesIO(raw))
        body = "\n".join(p.text for p in word.paragraphs)
        self.assertIn(self.user_text, body)
        self.assertIn("ЧЕРНОВИК", body)
        self.assertIn("⟦Подписант⟧", body)
        self.assertNotIn("приостанов", body.lower())
        self.assertIn("СИНТЕТИКА-42", word.sections[0].header.paragraphs[0].text)
        self.assertEqual(word.tables[0].cell(0, 0).text, "Уникальный элемент формы")
        self.assertEqual(self.c.get(url + "/word").raise_for_status().content, raw)
        with ZipFile(
            io.BytesIO(self.c.get(url + "/package").raise_for_status().content)
        ) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["fields"]["Текст письма"]["doc"], "request")
            self.assertIn(
                "не источник фактов", manifest["fields"]["Текст письма"]["ref"]
            )
            source = manifest["sources"][self.link]
            self.assertEqual(z.read(source["file"]), self.raw)
            self.assertEqual(source["libraryRevision"], self.rev)
        # Revoked source excludes both old Word and dossier, never fallback.
        self.c.delete(
            self.b + "/shared-sources/" + self.link,
            params={"version": snapshot(self.c, self.b)["project"]["version"]},
        ).raise_for_status()
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)

    def test_native_pin_and_same_name_never_grants_form(self):
        d = self.create(self.a)
        self.assertEqual(d["activeTemplate"], self.form["id"])
        d = (
            self.update(self.a, d, self.user_text)
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        self.assertEqual(d["stage"], "verified", d.get("failure"))
        url = self.a + "/orders/" + d["id"] + "/word"
        old = self.c.get(url).raise_for_status().content
        # An explicit review changes the edition even if underlying bytes are unchanged.
        current = (
            self.c.get(self.a + "/docs/" + self.form["id"]).raise_for_status().json()
        )
        self.c.post(
            self.a + "/docs/" + self.form["id"] + "/review",
            json={
                "kind": "letter_form",
                "scope": "organization",
                "status": "confirmed",
                "version": current["revision"],
                "facts": [
                    {
                        "key": f["key"],
                        "ref": f["ref"],
                        "value": f["value"],
                        "state": "confirmed",
                    }
                    for f in current["facts"]
                ],
            },
        ).raise_for_status()
        self.assertEqual(self.c.get(url).status_code, 409)
        # Another project with identical role/card name has no inherited form.
        outsider = project(self.c, "Соседняя канцелярия")
        r = (
            self.c.post(
                outsider + "/command", json={"query": self.query, "automatic": True}
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(r["result"]["kind"], "clarify")
        self.assertEqual(r["result"]["intent"], "purpose")
        self.assertFalse(r["project"]["drafts"])
        # The form must be explicitly selected at its new revision.
        refreshed = snapshot(self.c, self.a)["project"]["drafts"][0]
        self.assertEqual(refreshed["stage"], "blocked")
        self.assertIn("Редакция бланка", refreshed["warnings"][0])
        again = (
            self.update(self.a, refreshed, self.user_text)
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        self.assertEqual(again["stage"], "verified", again.get("failure"))
        self.assertIsInstance(old, bytes)


if __name__ == "__main__":
    unittest.main()
