"""Independent synthetic agreement/control forms, no real project documents."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from server import form_fields, table_sample, forms
from test_shared_library import project, session, upload
from test_table_sample import shape


def complex_form():
    doc=Document()
    t=doc.add_table(rows=19,cols=6)
    t.cell(0,0).merge(t.cell(0,5)).text="Карточка"
    t.cell(1,0).merge(t.cell(1,5)).text="контроля оборудования"
    t.cell(2,0).merge(t.cell(3,2)).text="ПРЕЖНИЙ ОБЪЕКТ-СТАРОЕ"
    t.cell(4,0).merge(t.cell(4,2)).text="(наименование объекта капитального строительства, адрес)"
    t.cell(5,0).merge(t.cell(5,5)).text="Представитель застройщика"
    t.cell(6,0).text="Фамилия, имя, отчество (при наличии)"
    t.cell(6,1).text="ПРЕЖНЕЕ ИМЯ"
    t.cell(6,2).text="Должность"
    t.cell(6,3).text="ПРЕЖНЯЯ ДОЛЖНОСТЬ"
    t.cell(7,0).merge(t.cell(7,5)).text="Представитель лица, осуществляющего строительство"
    t.cell(8,0).text="Фамилия, имя, отчество"
    t.cell(8,1).text="СТАРОЕ ИМЯ"
    t.cell(8,2).text="Реквизиты документа, подтверждающего полномочия"
    t.cell(8,3).text="ДОВЕРЕННОСТЬ-СТАРАЯ"
    t.cell(9,0).text="ПРЕЖНЯЯ ДАТА\n(дата начала работ)"
    t.cell(10,0).text="ПРЕЖНЯЯ ДАТА\n(дата окончания работ)"
    t.cell(11,0).text="Наименование применённых материалов"
    t.cell(11,1).merge(t.cell(11,3)).text="СТАРЫЙ МАТЕРИАЛ"
    t.cell(12,0).text="Результат испытаний:"
    t.cell(12,1).text="СТАРЫЙ РЕЗУЛЬТАТ"
    t.cell(13,0).text="Работы завершены в старом помещении"
    t.cell(14,0).text="1. К освидетельствованию предъявлены следующие работы"
    t.cell(14,1).text="СТАРЫЕ РАБОТЫ"
    t.cell(15,0).text="{{Класс точности}}"
    t.cell(16,0).text="Номер и дата договора: ПРЕЖНИЙ-99"
    t.cell(17,0).text="Проектный объём работ"
    t.cell(17,1).text="999 м"
    t.cell(18,0).text="Фактический объём работ"
    t.cell(18,1).text="777 м"
    out=io.BytesIO();doc.save(out)
    return out.getvalue()


def caption_form():
    d=Document()
    d.add_paragraph("Протокол измерений")
    t=d.add_table(rows=8,cols=4)
    t.cell(0,0).merge(t.cell(0,3)).text="ПРЕЖНИЙ ОБЪЕКТ"
    t.cell(1,0).merge(t.cell(1,3)).text="(наименование объекта строительства)"
    t.cell(2,0).text="Фамилия, имя, отчество и должность"
    t.cell(2,1).text="СТАРОЕ ИМЯ"
    t.cell(3,0).merge(t.cell(3,3)).text="Основание полномочий:"
    t.cell(4,0).merge(t.cell(4,3)).text="ПРЕЖНИЙ ДОКУМЕНТ"
    t.cell(5,0).text="Работы завершены в старом помещении"
    t.cell(6,0).text="{{Класс точности}}"
    out=io.BytesIO();d.save(out)
    return out.getvalue()


class SemanticPhysicalFields(unittest.TestCase):
    def test_physical_vertical_merge_and_participant_roles(self):
        raw=complex_form()
        result=table_sample.derive(raw,"Создай карточку контроля оборудования")
        self.assertIsNotNone(result)
        self.assertGreaterEqual(len(result["fieldMap"]),10,result["fieldMap"])
        self.assertEqual(shape(raw),shape(result["raw"]))
        fields=result["fieldMap"]
        obj=next(h for h in fields if h["canonical"]=="Объект")
        self.assertEqual(obj["labelCoordinate"]["row"],5)
        self.assertEqual(obj["valueCoordinate"]["row"],3)
        self.assertEqual(obj["valueCoordinate"]["span"],3)
        self.assertEqual(obj["placement"],"caption_above")
        names=[h for h in fields if h["canonical"]=="ФИО"]
        self.assertEqual(len(names),2,names)
        self.assertEqual(names[0]["participantRoles"],["Застройщик"])
        self.assertIn("Подрядчик",names[1]["participantRoles"])
        self.assertIn("Генподрядчик",names[1]["participantRoles"])
        self.assertEqual(names[1]["confidence"],"manual")
        self.assertNotEqual(names[0]["field"],names[1]["field"])
        dates=[h for h in fields if h["canonical"]=="Дата работ"]
        self.assertEqual({h["field"] for h in dates},{"Дата работ — начало","Дата работ — окончание"})
        self.assertTrue(all(h["placement"]=="caption_inline" for h in dates))
        volumes=[h for h in fields if h["canonical"]=="Объём"]
        self.assertEqual({h["field"] for h in volumes},{"Объём — проект","Объём — факт"})
        self.assertEqual({h["sourceRole"] for h in volumes},{"planned","actual"})
        self.assertTrue(all(not h["participantRoles"] for h in volumes))
        self.assertEqual(len({h["field"] for h in fields}),len(fields))
        self.assertEqual(len({h["outputSlot"]["id"] for h in fields}),len(fields))
        with ZipFile(io.BytesIO(result["raw"])) as z:
            xml=z.read("word/document.xml").decode()
            for old in ("ПРЕЖНИЙ","ПРЕЖНЕЕ","СТАРЫЙ","СТАРАЯ","999 м","777 м","Работы завершены в старом помещении"):
                self.assertNotIn(old,xml)
        for h in fields:
            self.assertNotIn("ПРЕЖН",h["label"])

    def test_unrelated_form_manual_composite_and_below(self):
        raw=caption_form()
        r=table_sample.derive(raw,"Создай протокол измерений")
        self.assertIsNotNone(r)
        composite=next(h for h in r["fieldMap"] if "Фамилия" in h["label"])
        self.assertIsNone(composite["canonical"])
        self.assertEqual(composite["confidence"],"manual")
        self.assertEqual({c["key"] for c in composite["choices"]},{"ФИО","Должность"})
        below=next(h for h in r["fieldMap"] if h["canonical"]=="Полномочия")
        self.assertEqual(below["placement"],"below")
        self.assertEqual(below["valueCoordinate"]["row"],5)
        manual=next(h for h in r["fieldMap"] if "Класс точности" in h["label"])
        self.assertIsNone(manual["canonical"])
        self.assertEqual(manual["choices"],[])
        self.assertEqual(shape(raw),shape(r["raw"]))

    def test_public_api_draft_and_zip_keep_all_fields_blank(self):
        c=session();p=project(c,"Новый синтетический объект")
        raw=complex_form()
        src=upload(c,p,"Образец-77.docx",raw,"knowledge","rules","other",confirm=False)
        q="Создай карточку контроля оборудования"
        response=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        self.assertEqual(response["result"]["kind"],"draft",response["result"])
        draft=response["project"]["drafts"][0]
        self.assertEqual(draft["activeTemplate"],src["id"])
        self.assertTrue(draft["layoutOnly"])
        self.assertEqual(draft["stage"],"verified",(draft["warnings"],draft.get("failure")))
        hints=draft["formFieldMap"]
        self.assertGreaterEqual(len(hints),10)
        self.assertEqual(set(draft["fields"]),{h["field"] for h in hints})
        self.assertTrue(all(v is None for v in draft["fields"].values()))
        url=p+"/orders/"+draft["id"]
        word=c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(word))
        self.assertEqual(c.get(p+"/docs/"+src["id"]+"/file").content,raw)
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["formFieldMap"],hints)
            self.assertFalse(manifest["sources"][src["id"]]["originalIncluded"])
            xml=ZipFile(io.BytesIO(z.read("draft.docx"))).read("word/document.xml").decode()
            self.assertNotIn("[уточнить]",xml)
            self.assertNotIn("⟦",xml)
            self.assertIn("ФИО — Застройщик",manifest["missing"])
            self.assertNotIn("ПРЕЖНЕЕ ИМЯ",xml)
        actual=c.get(p+"/docs/"+src["id"]).json()
        self.assertEqual(actual["status"],"review")
        c.post(p+"/docs/"+src["id"]+"/review",json={"status":"rejected","version":actual["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(url+"/word").status_code,409)

    def test_side_by_side_parties_and_blank_spacers_do_not_mix(self):
        doc=Document()
        doc.add_paragraph("Карточка контроля")
        t=doc.add_table(rows=13,cols=6)
        t.cell(0,0).merge(t.cell(0,2)).text="Представитель заказчика"
        t.cell(0,3).merge(t.cell(0,5)).text="Представитель подрядчика"
        # 8 physical spacer rows: context remains tied to grid, not row count.
        t.cell(9,0).text="Ф.И.О. представителя"
        t.cell(9,1).merge(t.cell(9,2)).text="ПРЕЖНЕЕ ИМЯ А"
        t.cell(9,3).text="Ф.И.О. представителя"
        t.cell(9,4).merge(t.cell(9,5)).text="ПРЕЖНЕЕ ИМЯ Б"
        t.cell(10,0).text="Должность"
        t.cell(10,1).text="ПРЕЖНЯЯ ДОЛЖНОСТЬ А"
        t.cell(10,3).text="Должность"
        t.cell(10,4).text="ПРЕЖНЯЯ ДОЛЖНОСТЬ Б"
        out=io.BytesIO();doc.save(out);raw=out.getvalue()
        d=table_sample.derive(raw,"Создай карточку контроля")
        self.assertIsNotNone(d)
        names=[h for h in d["fieldMap"] if h["canonical"]=="ФИО"]
        self.assertEqual(len(names),2,names)
        self.assertEqual({h["valueCoordinate"]["column"]:h["participantRoles"] for h in names},
                         {2:["Заказчик"],5:["Подрядчик"]})
        self.assertEqual({h["field"] for h in names},{"ФИО — Заказчик","ФИО — Подрядчик"})
        self.assertEqual(shape(raw),shape(d["raw"]))

    def test_generic_printed_work_clauses_and_long_role_descriptors(self):
        doc=Document()
        doc.add_paragraph("Акт освидетельствования скрытых работ")
        t=doc.add_table(rows=12,cols=4)
        t.cell(0,0).text="Лицо, осуществляющее подготовку проектной документации"
        t.cell(0,1).text="СТАРАЯ ФИРМА"
        t.cell(1,0).text="Представитель лица, осуществляющего подготовку проектной документации"
        t.cell(1,1).text="СТАРЫЙ ПОДПИСАНТ"
        t.cell(2,0).text="Работы выполнены по проектной документации"
        t.cell(2,1).text="СТАРЫЙ ЧЕРТЁЖ"
        t.cell(3,0).text="При выполнении работ применены"
        t.cell(3,1).text="СТАРЫЙ МАТЕРИАЛ"
        t.cell(4,0).text="Предъявлены документы, подтверждающие соответствие работ предъявляемым к ним требованиям"
        t.cell(4,1).text="СТАРЫЙ СЕРТИФИКАТ"
        t.cell(5,0).text="Даты: начала работ"
        t.cell(5,1).text="01.01.2020"
        t.cell(6,0).text="Даты: окончания работ"
        t.cell(6,1).text="02.01.2020"
        t.cell(7,0).text="Работы завершены в помещении старого объекта"
        out=io.BytesIO();doc.save(out);raw=out.getvalue()
        result=table_sample.derive(raw,"Подготовь АОСР")
        self.assertIsNotNone(result)
        m=result["fieldMap"]
        self.assertTrue(any(h["canonical"]=="Проектировщик" for h in m))
        self.assertTrue(any(h["canonical"]=="Подписант" and h["participantRoles"]==["Проектировщик"] for h in m))
        self.assertTrue(any(h["canonical"]=="Чертёж" and "Работы выполнены" in h["label"] for h in m))
        self.assertTrue(any(h["canonical"]=="Материал" for h in m))
        docs=next(h for h in m if h["label"].startswith("Предъявлены документы"))
        self.assertIsNone(docs["canonical"])
        self.assertEqual({c["key"] for c in docs["choices"]},{"Сертификат","Протокол","Исполнительная схема"})
        self.assertEqual({h["field"] for h in m if h["canonical"]=="Дата работ"},{"Дата работ — начало","Дата работ — окончание"})
        with ZipFile(io.BytesIO(result["raw"])) as z:
            xml=z.read("word/document.xml").decode()
            self.assertNotIn("СТАРЫЙ",xml)
            self.assertNotIn("Работы завершены в помещении старого объекта",xml)
