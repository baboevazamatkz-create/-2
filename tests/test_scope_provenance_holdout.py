import unittest

from test_pending_typed_blank import aosr, word
from test_shared_library import project, session, upload


class ScopeProvenanceHoldout(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Стойка Норд")

    def order(self, kind, query, template, **options):
        return (
            self.c.post(
                self.p + "/orders",
                json={
                    "type": kind,
                    "query": query,
                    "partial": True,
                    "template": template,
                    **options,
                },
            )
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )

    def test_no_journal_does_not_promote_knowledge_drawing(self):
        native = upload(
            self.c,
            self.p,
            "Проектная форма.docx",
            aosr(),
            "organization",
            "company",
            "aosr_form",
        )
        upload(
            self.c,
            self.p,
            "Типовой чертеж.txt",
            "Работы: Монтаж лотков\nЧертёж: SYNT-FOREIGN-19\nЛист: 8\nРедакция: 3".encode(),
            "knowledge",
            "rules",
            "design",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", native["id"])
        self.assertIsNone(d["fields"]["Чертёж"], d["fields"]["Чертёж"])
        self.assertIsNone(d["fields"]["Лист"])
        actual = upload(
            self.c,
            self.p,
            "Чертеж объекта.txt",
            "Работы: Монтаж лотков\nЧертёж: SYNT-LOCAL-51\nЛист: 9\nРедакция: 2".encode(),
            "project",
            "site",
            "design",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", native["id"])
        self.assertEqual(d["fields"]["Чертёж"]["value"], "SYNT-LOCAL-51")
        self.assertEqual(d["fields"]["Чертёж"]["doc"], actual["id"])

    def test_old_knowledge_notification_not_fact_on_letter(self):
        form = upload(
            self.c,
            self.p,
            "Письмо-форма.docx",
            word(
                "Уведомление о приостановлении работ",
                "Работы: {{Работы}}",
                "Основание: {{Основание}}",
                "Период: {{Период}}",
                "Предлагаемый срок: {{Новый срок}}",
            ),
            "organization",
            "company",
            "pause_form",
        )
        raw = lambda label: (
            "Работы: "
            + label
            + "\nОснование: "
            + label
            + "\nПериод: "
            + label
            + "\nНовый срок: "
            + label
        ).encode()
        upload(
            self.c,
            self.p,
            "Образец уведомления.txt",
            raw("SYNTHETIC OLD NOTICE"),
            "knowledge",
            "rules",
            "record",
        )
        d = self.order(
            "letter", "Составь уведомление о приостановлении работ", form["id"]
        )
        for k in ("Работы", "Основание", "Период", "Новый срок"):
            self.assertIsNone(d["fields"][k], d["fields"][k])
        actual = upload(
            self.c,
            self.p,
            "Ведомость событий.txt",
            raw("SYNTHETIC CURRENT EVENT"),
            "project",
            "site",
            "record",
        )
        d = self.order(
            "letter", "Составь уведомление о приостановлении работ", form["id"]
        )
        for k in ("Работы", "Основание", "Период", "Новый срок"):
            self.assertEqual(d["fields"][k]["doc"], actual["id"])

    def test_explicit_other_site_conflicts_with_selected_card(self):
        self.c.post(
            self.p + "/blocks",
            json={
                "id": "site2",
                "type": "object",
                "kind": "",
                "name": "Площадка Восток",
                "x": 0,
                "y": 0,
            },
        ).raise_for_status()
        native = upload(
            self.c,
            self.p,
            "Форма АОСР.docx",
            aosr(),
            "organization",
            "company",
            "aosr_form",
        )
        for name, block, date in [
            ("Журнал норд.txt", "site", "12.05.2026"),
            ("Журнал восток.txt", "site2", "23.06.2026"),
        ]:
            upload(
                self.c,
                self.p,
                name,
                ("Работы: Монтаж лотков\nДата работ: " + date).encode(),
                "project",
                block,
                "journal",
            )
        d = self.order(
            "aosr",
            "Подготовь АОСР на монтаж лотков по объекту Стойка Норд",
            native["id"],
            block="site",
        )
        self.assertEqual(d["fields"]["Дата работ"]["value"], "12.05.2026")
        bad = self.order(
            "aosr",
            "Подготовь АОСР на монтаж лотков по объекту Стойка Норд",
            native["id"],
            block="site2",
        )
        self.assertTrue(bad["blocked"], bad["fields"]["Дата работ"])
        self.assertIsNone(bad["fields"]["Дата работ"])
        self.assertFalse(bad["artifact"])
        missing = self.order(
            "aosr",
            "Подготовь АОСР на монтаж лотков по объекту Несуществующий",
            native["id"],
            block="site2",
        )
        self.assertTrue(missing["blocked"], missing["fields"]["Дата работ"])
        self.assertIsNone(missing["fields"]["Дата работ"])

    def test_selected_subcontractor_does_not_sign_as_other_general_contractor(self):
        response = (
            self.c.post(
                "/api/projects?own=ours",
                json={
                    "project": {"name": "Площадка Суб"},
                    "blocks": [
                        {"id": "site", "type": "object", "name": "Площадка Суб"},
                        {
                            "id": "gen",
                            "type": "organization",
                            "kind": "Генподрядчик",
                            "name": "Ген Альфа",
                        },
                        {
                            "id": "ours",
                            "type": "organization",
                            "kind": "Субподрядчик",
                            "name": "Суб Бета",
                        },
                    ],
                },
            )
            .raise_for_status()
            .json()
        )
        self.p = "/api/p/" + response["project"]["id"]
        form = upload(
            self.c,
            self.p,
            "Форма АОСР.docx",
            aosr("Подписант: {{Подписант}}"),
            "organization",
            "ours",
            "aosr_form",
        )
        upload(
            self.c,
            self.p,
            "Приказ ген.txt",
            "Приказ: Г-2\nГенподрядчик: Ген Альфа\nФИО: Старый Чужой Представитель\nПолномочия: Подписание АОСР".encode(),
            "organization",
            "gen",
            "authority",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", form["id"])
        self.assertIsNone(d["fields"]["Подписант"], d["fields"]["Подписант"])
        own = upload(
            self.c,
            self.p,
            "Приказ суб.txt",
            "Приказ: С-1\nСубподрядчик: Суб Бета\nФИО: Свой Представитель Суб\nПолномочия: Подписание АОСР".encode(),
            "organization",
            "ours",
            "authority",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", form["id"])
        self.assertEqual(d["fields"]["Подписант"]["doc"], own["id"])
        self.c.post(
            self.p + "/blocks",
            json={
                "id": "other-sub",
                "type": "organization",
                "kind": "Субподрядчик",
                "name": "Суб Гамма",
                "x": 0,
                "y": 0,
            },
        ).raise_for_status()
        upload(
            self.c,
            self.p,
            "Второй суб.txt",
            "Приказ: С-2\nСубподрядчик: Суб Гамма\nФИО: Другой Представитель\nПолномочия: Подписание АОСР".encode(),
            "organization",
            "other-sub",
            "authority",
        )
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", form["id"])
        self.assertEqual(d["fields"]["Подписант"]["doc"], own["id"])
        # Once the own source is rejected, even a valid same-role authority
        # of another participant cannot substitute for it.
        self.c.post(
            self.p + "/docs/" + own["id"] + "/review",
            json={"status": "rejected", "version": own["revision"], "facts": []},
        ).raise_for_status()
        d = self.order("aosr", "Подготовь АОСР на монтаж лотков", form["id"])
        self.assertIsNone(d["fields"]["Подписант"])

    def test_same_project_and_file_names_do_not_mix_between_owners(self):
        c1, c2 = self.c, session()
        projects = [
            (c1, project(c1, "Причал Северный"), "Лоток стальной"),
            (c1, project(c1, "Причал Северный"), "Лоток алюминиевый"),
            (c2, project(c2, "Причал Северный"), "Лоток пластиковый"),
        ]
        sources = []
        for client, target, material in projects:
            form = upload(
                client,
                target,
                "АОСР.docx",
                aosr(),
                "organization",
                "company",
                "aosr_form",
            )
            doc = upload(
                client,
                target,
                "Журнал работ.txt",
                (
                    "Работы: Монтаж лотков\nДата работ: 14.04.2026\nМатериал: "
                    + material
                ).encode(),
                "project",
                "site",
                "journal",
            )
            sources.append((form["id"], doc["id"]))
        for index, (client, target, material) in enumerate(projects):
            form_id, _doc_id = sources[index]
            response = (
                client.post(
                    target + "/orders",
                    json={
                        "type": "aosr",
                        "query": "Подготовь АОСР на монтаж лотков",
                        "template": form_id,
                        "partial": True,
                    },
                )
                .raise_for_status()
                .json()
            )
            draft = response["project"]["drafts"][0]
            self.assertEqual(draft["fields"]["Материал"]["value"], material)
            self.assertEqual(draft["fields"]["Дата работ"]["value"], "14.04.2026")
            for other_index, (foreign_form, foreign_doc) in enumerate(sources):
                if other_index == index:
                    continue
                self.assertEqual(
                    client.get(target + "/docs/" + foreign_doc + "/file").status_code,
                    404,
                )
                self.assertEqual(
                    client.get(target + "/docs/" + foreign_form).status_code, 404
                )
                self.assertNotIn(foreign_doc, str(draft))
                self.assertNotIn(projects[other_index][2], str(draft))
        self.assertEqual(
            c2.get(projects[0][1] + "/docs/" + sources[0][1] + "/file").status_code, 404
        )
        self.assertEqual(
            c1.get(projects[2][1] + "/docs/" + sources[2][1] + "/file").status_code, 404
        )
