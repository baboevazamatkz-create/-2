"""Derived forms: current evidence enters exact physical slots (synthetic only)."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document

from server import forms
from test_shared_library import project, session, snapshot, upload
from test_table_sample import shape


def specimen(title):
    doc = Document()
    doc.add_paragraph(title)
    table = doc.add_table(rows=14, cols=4)
    for i, label in enumerate([
        "Объект", "Генподрядчик", "Работы", "Материал", "Партия", "Чертёж",
        "Сертификат", "Дата работ", "Подписант", "Участок", "Участок",
        "Проектный объём работ", "Фактический объём работ", "Требуется",
    ]):
        table.cell(i,0).text = label
        table.cell(i,1).merge(table.cell(i,3)).text = "СТАРЫЕ ДАННЫЕ-" + str(i)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class DerivedGrounding(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Станция Клён")
        self.title = "Акт освидетельствования скрытых работ"
        self.raw = specimen(self.title)
        self.form = upload(self.c, self.p, "Форма-9.docx", self.raw,
                           "knowledge", "rules", "other", confirm=False)

    def evidence(self, name, text, kind, confirm=True):
        return upload(self.c, self.p, name, text.encode("utf-8"),
                      "project", "site", kind, confirm=confirm)

    def populate(self):
        self.contract = self.evidence("Договор.txt",
              "Договор: КЛ-35\nОбъект: Станция Клён\nГенподрядчик: Фиктивный Маяк", "contract")
        self.journal = self.evidence("Журнал кабелей.txt",
              "Работы: Монтаж аварийного освещения\nМатериал: Кабель К-6\nПартия: П-724\nДата работ: 02.12.2026\nУчасток: Север\nОбъём: 47\nЕдиница: м", "journal")
        self.design = self.evidence("Чертёж 1.txt",
              "Работы: Монтаж аварийного освещения\nУчасток: Север\nЧертёж: ЭОМ-12", "design")
        self.cert = self.evidence("Сертификат.txt",
              "Материал: Кабель К-6\nПартия: П-724\nСертификат: С-667", "certificate")
        self.evidence("Журнал соседней работы.txt",
              "Работы: Монтаж рабочего освещения\nМатериал: КАБЕЛЬ-НЕ-БРАТЬ\nПартия: ДРУГАЯ\nУчасток: Юг", "journal")
        self.evidence("Чужой сертификат.txt",
              "Материал: Кабель К-6\nПартия: ДРУГАЯ\nСертификат: НЕ-БРАТЬ", "certificate")
        self.requirement = upload(self.c,self.p,"Регламент.txt",
              "Работы: Монтаж аварийного освещения\nТребуется: Проверка непрерывности Р-4".encode(),
              "knowledge","rules","standard")
        upload(self.c,self.p,"Регламент другой работы.txt",
              "Работы: Монтаж рабочего освещения\nТребуется: НЕ-БРАТЬ".encode(),
              "knowledge","rules","standard")

    def create(self, query="Подготовь АОСР на монтаж аварийного освещения"):
        d = self.c.post(self.p + "/command", json={"query": query, "automatic": True}).raise_for_status().json()
        self.assertEqual(d["result"]["kind"], "draft", d["result"])
        draft = next(x for x in d["project"]["drafts"] if x["id"] == d["result"]["draft"])
        self.assertEqual(draft["activeTemplate"], self.form["id"], draft["warnings"])
        self.assertTrue(draft["layoutOnly"])
        return draft

    def test_real_word_cross_source_exact_cells(self):
        self.populate()
        draft = self.create()
        expected = {"Объект": ("Станция Клён", self.contract["id"]),
                    "Генподрядчик": ("Фиктивный Маяк", self.contract["id"]),
                    "Работы": ("Монтаж аварийного освещения", self.journal["id"]),
                    "Материал": ("Кабель К-6", self.journal["id"]),
                    "Партия": ("П-724", self.journal["id"]),
                    "Чертёж": ("ЭОМ-12", self.design["id"]),
                    "Сертификат": ("С-667", self.cert["id"]),
                    "Требуется": ("Проверка непрерывности Р-4", self.requirement["id"])}
        populated = {k:(v["value"],v["doc"]) for k,v in draft["fields"].items() if v}
        self.assertEqual(populated, expected, (draft["formFieldMap"], draft["warnings"]))
        url = self.p + "/orders/" + draft["id"]
        word = self.c.get(url + "/word").raise_for_status().content
        self.assertEqual(shape(word),shape(self.raw))
        with ZipFile(io.BytesIO(word)) as z:
            root = forms.xml(z.read("word/document.xml"))
            ps = list(root.iter(forms.W+"p"))
            text = "\n".join(forms.content(p) for p in ps)
            for h in draft["formFieldMap"]:
                if h["field"] in expected:
                    self.assertIn(expected[h["field"]][0], forms.content(ps[h["outputSlot"]["paragraph"]-1]))
            for old in ("СТАРЫЕ ДАННЫЕ", "НЕ-БРАТЬ", "02.12.2026"):
                self.assertNotIn(old,text)
            self.assertGreaterEqual(text.count("[уточнить]"),3)
            self.assertNotIn("⟦",text)
            self.assertIn("Дата работ",draft["missing"])
            self.assertIn("Подписант",draft["missing"])
            self.assertTrue(any(k.startswith("Участок") for k in draft["missing"]))
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual({k:(v["value"],v["doc"]) for k,v in manifest["fields"].items() if v},expected)
            self.assertFalse(manifest["sources"][self.form["id"]]["originalIncluded"])
            self.assertEqual(manifest["formFieldMap"],draft["formFieldMap"])
        self.assertEqual(self.c.get(self.p+"/docs/"+self.form["id"]+"/file").content,self.raw)
        # Make old draft inactive, revoke linked actual source, and refuse stale Word.
        self.create("Подготовь АОСР на монтаж рабочего освещения")
        self.c.post(self.p+"/docs/"+self.journal["id"]+"/review",json={
            "status":"rejected","version":self.journal["revision"],"facts":[]
        }).raise_for_status()
        self.assertEqual(self.c.get(url+"/word").status_code,409)

    def test_bare_subject_and_ambiguous_rows_do_not_fill_work(self):
        self.populate()
        bare = self.create("Подготовь АОСР")
        self.assertIsNone(bare["fields"]["Работы"])
        self.assertIsNone(bare["fields"]["Сертификат"])
        self.evidence("Другая строка журнала.txt",
            "Работы: Монтаж аварийного освещения\nМатериал: Альтернативный кабель\nПартия: П-99", "journal")
        d = self.create()
        self.assertIsNone(d["fields"]["Работы"])
        self.assertIsNone(d["fields"]["Материал"])
        self.assertIsNone(d["fields"]["Чертёж"])
        self.assertIsNone(d["fields"]["Сертификат"])
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,200)

    def test_unrelated_form_pending_only_stays_blank(self):
        self.title = "Карточка контроля покрытия"
        self.raw = specimen(self.title)
        self.form = upload(self.c,self.p,"Форма-10.docx",self.raw,"organization","company","other",confirm=False)
        self.evidence("Журнал покрытия.txt",
            "Работы: Нанесение защитного покрытия\nМатериал: Порошок-У", "journal", confirm=False)
        d=self.create("Создай карточку контроля покрытия на нанесение защитного покрытия")
        self.assertTrue(all(v is None for v in d["fields"].values()))
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,200)



    def test_unrelated_confirmed_subject_and_preposition_in_heading(self):
        self.title = "Лист по контролю покрытия"
        self.raw = specimen(self.title)
        self.form = upload(self.c,self.p,"Форма-11.docx",self.raw,"organization","company","other",confirm=False)
        journal = self.evidence("Журнал покрытия.txt",
            "Работы: Нанесение защитного покрытия\nМатериал: Порошок-У", "journal")
        self.evidence("Комплексный журнал.txt",
            "Работы: Нанесение защитного покрытия и окраска каркаса\nМатериал: НЕ-БРАТЬ", "journal")
        draft = self.create("Создай лист по контролю покрытия на нанесение защитного покрытия")
        self.assertEqual(draft["fields"]["Работы"]["doc"],journal["id"])
        self.assertEqual(draft["fields"]["Материал"]["value"],"Порошок-У")
        self.assertEqual(self.c.get(self.p+"/orders/"+draft["id"]+"/word").status_code,200)

    def test_long_compound_label_compact_word_not_metadata(self):
        self.title="Лист регистрации представителей"
        label = ("Фамилия, имя, отчество, должность и реквизиты документа, "
                 "подтверждающего полномочия представителя заказчика")
        doc=Document()
        doc.add_paragraph(self.title)
        table=doc.add_table(rows=4,cols=3)
        table.cell(0,0).text="СТАРОЕ ИМЯ"
        table.cell(1,0).text="("+label+")"
        table.cell(2,0).text="Материал"
        table.cell(2,1).text="СТАРЫЙ МАТЕРИАЛ"
        stream=io.BytesIO();doc.save(stream);self.raw=stream.getvalue()
        self.form=upload(self.c,self.p,"Форма-12.docx",self.raw,"organization","company","other",confirm=False)
        draft=self.create("Создай лист регистрации представителей")
        hint=next(h for h in draft["formFieldMap"] if h["label"]==label)
        self.assertIsNone(hint["canonical"])
        self.assertEqual(hint["confidence"],"manual")
        self.assertGreater(len(hint["field"]),32)
        self.assertIsNone(draft["fields"][hint["field"]])
        url=self.p+"/orders/"+draft["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(self.raw))
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            text=" ".join(forms.content(p) for p in ps)
            self.assertEqual(forms.content(ps[hint["outputSlot"]["paragraph"]-1]),"[уточнить]")
            self.assertIn(label,text)
            self.assertNotIn(hint["field"],text)
            self.assertNotIn("СТАРОЕ ИМЯ",text)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertIn(hint,manifest["formFieldMap"])
            self.assertIn(hint["field"],manifest["missing"])
