"""Native originals must still exist and match before a verified Word can issue."""

import unittest
from unittest.mock import patch

import test_correspondence as samples
import test_form_profile as profiles
from test_shared_library import project, session, snapshot, upload

from server.storage import database


def corrupt(path, key, data=b"damaged synthetic bytes"):
    with database() as con:
        con.execute(
            "UPDATE files SET data=? WHERE project=? AND doc=?",
            (data, path.rsplit("/", 1)[-1], key),
        )


class NativeSourceIntegrity(unittest.TestCase):
    def rejected(self, c, path, draft, key):
        url = path + "/orders/" + draft["id"]
        self.assertEqual(c.get(path + "/docs/" + key + "/file").status_code, 409)
        self.assertEqual(c.get(url + "/word").status_code, 409)
        self.assertEqual(c.get(url + "/package").status_code, 409)
        with patch(
            "server.preview.page", side_effect=AssertionError("do not render")
        ) as render:
            self.assertEqual(
                c.get(
                    url + "/preview/1", params={"sha": draft["artifact"]["sha256"]}
                ).status_code,
                409,
            )
            render.assert_not_called()
        state = snapshot(c, path)["project"]
        view = next(x for x in state["drafts"] if x["id"] == draft["id"])
        self.assertFalse(view["artifact"])
        self.assertEqual(view["stage"], "failed")

    def test_native_stationery_corruption_blocks_word_preview_zip_and_original(self):
        sample = samples.Correspondence(
            "test_native_pin_and_same_name_never_grants_form"
        )
        sample.setUp()
        draft = sample.create(sample.a)
        draft = (
            sample.update(sample.a, draft, sample.user_text)
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        self.assertEqual(draft["stage"], "verified")
        url = sample.a + "/orders/" + draft["id"]
        raw = sample.c.get(url + "/word").raise_for_status().content
        key = sample.form["id"]
        self.assertEqual(
            sample.c.get(sample.a + "/docs/" + key + "/file").content, sample.raw
        )
        self.assertEqual(sample.c.get(url + "/package").status_code, 200)
        corrupt(sample.a, key)
        self.rejected(sample.c, sample.a, draft, key)
        # If the exact documented bytes are restored, previously verified Word
        # can issue again (user-authored correspondence is not a file source).
        corrupt(sample.a, key, sample.raw)
        self.assertEqual(sample.c.get(url + "/word").content, raw)

    def test_used_native_evidence_bytes_required_but_unrelated_corruption_not(self):
        c = session()
        path = project(c, "Синтетическая проверка")
        work = "Монтаж фильтра Ф-724"
        estimate_raw = f"Работы;Объём;Единица\n{work};31;шт\n".encode()
        estimate = upload(
            c, path, "Смета.csv", estimate_raw, "project", "site", "estimate"
        )
        form = upload(
            c,
            path,
            "Форма.docx",
            profiles.word("Лист планирования", ["Работы", "Объём", "Единица"]),
            "knowledge",
            "rules",
            "custom_form",
        )
        payload = {
            "version": form["revision"],
            "projectVersion": snapshot(c, path)["project"]["version"],
            "purpose": "planned",
            "anchor": {
                "role": "planned",
                "scope": "project",
                "kind": "estimate",
                "key": "Работы",
            },
            "slots": [
                {
                    "slot": slot["id"],
                    "role": "planned",
                    "scope": "project",
                    "kind": "estimate",
                }
                for slot in form["slots"]
            ],
        }
        c.post(
            path + "/docs/" + form["id"] + "/form-profile", json=payload
        ).raise_for_status()
        unrelated = upload(
            c, path, "Заметка.txt", b"unrelated synthetic", "project", "site", "record"
        )
        corrupt(path, unrelated["id"])
        response = (
            c.post(
                path + "/command",
                json={
                    "query": "Создай лист планирования для монтажа фильтра Ф-724",
                    "automatic": True,
                },
            )
            .raise_for_status()
            .json()
        )
        draft = next(
            d
            for d in response["project"]["drafts"]
            if d["id"] == response["result"]["draft"]
        )
        self.assertEqual(draft["stage"], "verified", draft)
        self.assertEqual(draft["fields"]["Объём"]["doc"], estimate["id"])
        url = path + "/orders/" + draft["id"]
        self.assertEqual(c.get(url + "/word").status_code, 200)
        self.assertEqual(c.get(url + "/package").status_code, 200)
        corrupt(path, estimate["id"])
        self.rejected(c, path, draft, estimate["id"])
