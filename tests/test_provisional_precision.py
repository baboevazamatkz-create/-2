"""Preliminary search: discriminating words before generic boilerplate.

Fixtures are invented, not a replay of any user's source document.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from server import knowledge, provisional
from test_shared_library import project, session


def document(lines, key="sample", name="Обследование.pdf", **extra):
    return {
        "id": key, "name": name, "ref": "", "version": 1, "revision": "digest1",
        "scope": "project", "kind": "record", "status": "review",
        "facts": [], "lines": [{"ref": ref, "text": text} for ref, text in lines],
        "ocr": True, "warnings": [], "uncertain": [],
        **extra,
    }


def graph(query, *docs):
    return SimpleNamespace(
        query=query, pending=list(docs), p={"id": "synthetic", "docs": list(docs)},
        blocked=False, conflicts=[], site="", company="", blocks={},
    )


class ProvisionalPrecision(unittest.TestCase):
    def search(self, query, *docs):
        with patch.object(knowledge, "semantic_enabled", return_value=False):
            return provisional.retrieve(graph(query, *docs))

    def test_topic_beats_repeated_request_modifiers_and_adversarial_cosine(self):
        distractors = [
            (f"Стр. {i} · 1", f"Условия выполнения работ, порядок допуска, пункт {i}.")
            for i in range(1, 151)
        ]
        relevant = ("Стр. 151 · 1", "Пробные образцы передаются представителю лаборатории.")
        d = document(distractors + [relevant])
        query = "Каковы условия передачи пробных образцов?"
        # Even an excessively high cosine for generic boilerplate cannot push
        # it ahead of the actual subject or fill five misleading result slots.
        with patch.object(knowledge, "semantic_enabled", return_value=True), patch.object(
            knowledge, "neural_scores", side_effect=lambda _pid, _q, passages:
            [0.86 if "образцы" in p else 0.99 for p in passages]
        ):
            hits = provisional.retrieve(graph(query, d))
        self.assertEqual([h["ref"] for h in hits], [relevant[0]], hits)
        self.assertEqual(hits[0]["text"], relevant[1])
        self.assertIn("не проверено", hits[0]["warning"])
        self.assertTrue(hits[0]["provisional"])

    def test_corpus_common_subject_alone_does_not_pad_rare_subject_results(self):
        lines = [(f"Стр. {n} · 1", f"Перечень материалов склада, лист {n}.")
                 for n in range(1, 70)]
        rare = ("Стр. 70 · 1", "Согласно ведомости катализатор хранится в закрытой таре.")
        doc = document(lines + [rare])
        hits = self.search("Где хранится катализатор из перечня материалов?", doc)
        self.assertIn(rare[0], [h["ref"] for h in hits])
        self.assertEqual(hits[0]["ref"], rare[0])
        self.assertTrue(all(h["ref"] == rare[0] for h in hits), hits)

    def test_inflected_root_and_exact_mark_without_wrong_mark(self):
        good = ("Стр. 12 · 1", "Поверочные измерения для дозиметра Д-17 проведены.")
        bad = ("Стр. 13 · 1", "Поверка дозиметров Д-170 осуществляется согласно плану.")
        doc = document([bad, good])
        with patch.object(knowledge, "semantic_enabled", return_value=True), patch.object(
            knowledge, "neural_scores", side_effect=lambda _pid, _q, ps: [0.99] * len(ps)
        ):
            hits = provisional.retrieve(graph("Каковы сроки поверки дозиметров Д-17?", doc))
        self.assertEqual([h["ref"] for h in hits], [good[0]], hits)
        self.assertIn("Д-17", hits[0]["text"])

    def test_explicit_work_requires_the_target_not_a_shared_operation(self):
        cable = ("Стр. 1 · 1", "Работы: монтаж кабельной линии.")
        support = ("Стр. 2 · 1", "Работы: монтаж стальной опоры.")
        removal = ("Стр. 3 · 1", "Работы: демонтаж кабельной линии.")
        power = ("Стр. 4 · 1", "Работы: прокладка силовых кабелей.")
        water = ("Стр. 5 · 1", "Работы: прокладка водопроводных труб.")
        records = [support, removal, water, power, cable]
        doc = document(records)
        for query, expected in (
            ("Каким обязательным условиям должен соответствовать монтаж кабельных линий?", cable),
            ("Какие требования предусмотрены при монтаже кабельной линии?", cable),
            ("Какие условия относятся к монтажу стальной опоры?", support),
            ("Требования к прокладке силовых кабелей", power),
            ("Что предусмотрено при демонтаже кабельных линий?", removal),
        ):
            with self.subTest(query=query), patch.object(
                knowledge, "semantic_enabled", return_value=True
            ), patch.object(knowledge, "neural_scores", side_effect=lambda _p, _q, ps: [0.99]*len(ps)):
                hits = provisional.retrieve(graph(query, doc))
                self.assertEqual([h["ref"] for h in hits], [expected[0]], hits)
                self.assertEqual(hits[0]["text"], expected[1])
                self.assertTrue(hits[0]["provisional"])

    def test_work_target_absent_even_high_cosine_cannot_suggest_different_member(self):
        doc = document([("Стр. 1 · 1", "Работы: монтаж стальной опоры.")])
        query = "Каким обязательным условиям должен соответствовать монтаж кабельных линий?"
        with patch.object(knowledge, "semantic_enabled", return_value=True), patch.object(
            knowledge, "neural_scores", return_value=[0.999]
        ):
            self.assertEqual(provisional.retrieve(graph(query, doc)), [])

    def test_modifier_only_request_still_searchable(self):
        doc = document([("Стр. 1", "Сроки контролируются руководителем.")])
        self.assertEqual(self.search("Какие сроки?", doc)[0]["ref"], "Стр. 1")

    def test_synonym_only_local_semantic_fallback(self):
        doc = document([
            ("Стр. 1 · 1", "По окончании смены оборудование отключается."),
            ("Стр. 2 · 1", "Рабочих доставляют автобусом на площадку."),
        ])
        with patch.object(knowledge, "semantic_enabled", return_value=True), patch.object(
            knowledge, "neural_scores", side_effect=lambda _pid, _q, ps:
            [0.89 if "автобусом" in p else 0.70 for p in ps]
        ):
            hits = provisional.retrieve(graph("Транспорт персонала", doc))
        self.assertEqual([h["ref"] for h in hits], ["Стр. 2 · 1"])
        self.assertEqual(hits[0]["ranking"], "hybrid")

    def test_exact_adjacent_source_citations_never_joined_or_cross_page(self):
        doc = document([
            ("Стр. 6 · 9", "Запись на предыдущей странице,"),
            ("Стр. 7 · 1", "Дозиметр передаётся в лабораторию"),
            ("Стр. 7 · 2", "в течение двух рабочих дней."),
            ("Стр. 7 · 3", "{{placeholder}}"),
            ("Стр. 8 · 1", "не относится к этому пункту."),
        ])
        hits = self.search("Куда передаётся дозиметр?", doc)
        by_ref = {h["ref"]: h for h in hits}
        self.assertEqual(hits[0]["ref"], "Стр. 7 · 1")
        self.assertTrue(by_ref["Стр. 7 · 2"]["adjacentContext"])
        self.assertEqual(by_ref["Стр. 7 · 2"]["text"], doc["lines"][2]["text"])
        self.assertTrue(all(h["provisional"] and h["revision"] == "digest1" for h in hits))
        self.assertNotIn("Стр. 6 · 9", by_ref)
        self.assertNotIn("Стр. 8 · 1", by_ref)
        self.assertNotIn("placeholder", str(hits))
        self.assertIn("отдельная выдержка", provisional.render(hits))

    def test_semantic_pool_bounded_and_diverse(self):
        docs = [
            document([(f"Стр. {i} · 1", f"Пункт {i}: описание.") for i in range(1, 220)]),
            document([("Стр. 1 · 1", "Смена транспортируется.")], key="second"),
        ]
        with patch.object(knowledge, "semantic_enabled", return_value=True), patch.object(
            knowledge, "neural_scores", side_effect=lambda _p, _q, ps: [0.0]*len(ps)
        ) as scores:
            provisional.retrieve(graph("Транспорт персонала", *docs))
        pool = scores.call_args.args[-1]
        self.assertLessEqual(len(pool), 96)
        self.assertIn("Смена транспортируется.", pool)

    def test_candidate_gates_unchanged(self):
        marker = ("Стр. 1 · 1", "Дозиметр передаётся в лабораторию.")
        stale = document([marker], key="stale")
        newer = document([("Стр. 2 · 1", "Иной текст.")], key="new", replaces="stale")
        shared = document([marker], key="shared", shared=True)
        denied = document([marker], key="denied", status="rejected")
        archive = document([marker], key="archive", kind="archive")
        self.assertFalse(self.search("Дозиметр", stale, newer, shared, denied, archive))


# A real API holdout complements the deliberately hostile unit cosine fixture.


class ProvisionalHttpPrecision(unittest.TestCase):
    def test_direct_subject_ranked_on_search_and_command_without_review(self):
        c = session()
        path = project(c, "Учебный контур")
        generic = "\n".join(f"Условия выполнения работ, пункт {i}." for i in range(1, 120))
        source = "Контрольные экземпляры протоколов передаются инженеру надзора."
        text = generic + "\n" + source
        with patch.object(knowledge, "semantic_enabled", return_value=False):
            upload = c.post(path+"/upload", params={"block":"site", "scope":"project"},
                            files={"file": ("Памятка.txt", text.encode())}).raise_for_status().json()
            key = upload["uploaded"]
            before = c.get(path+"/docs/"+key).raise_for_status().json()
            query = "Каковы условия передачи контрольных экземпляров протоколов?"
            hits = c.get(path+"/search", params={"q":query}).raise_for_status().json()
            self.assertEqual(hits[0]["text"], source)
            self.assertTrue(all(h["doc"] == key and h["provisional"] for h in hits))
            self.assertTrue(all(any(h["ref"] == line["ref"] and h["text"] in line["text"]
                                    for line in before["lines"]) for h in hits))
            outcome = c.post(path+"/command", json={"query": query, "automatic": True}
                             ).raise_for_status().json()["result"]
        self.assertEqual(outcome["kind"], "clarify")
        self.assertIn(source, outcome["answer"])
        self.assertIn("не проверено", outcome["answer"])
        after = c.get(path+"/docs/"+key).raise_for_status().json()
        self.assertEqual(after["status"], "review")
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["facts"], before["facts"])


if __name__ == "__main__":
    unittest.main()
