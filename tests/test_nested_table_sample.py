"""Independent nested-table layout acceptance; only synthetic specimens."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from fastapi import HTTPException

from server import forms, table_sample
from test_shared_library import project, session, upload
from test_table_sample import shape


def example(title="Акт технического осмотра", nested_columns=2):
    doc=Document()
    doc.add_paragraph(title+" № 99")
    t=doc.add_table(rows=4,cols=4)
    t.cell(0,0).merge(t.cell(0,3)).text="Объект: УСТАРЕВШИЙ ОБЪЕКТ"
    t.cell(1,0).text="Подписант: "
    container=t.cell(1,1).merge(t.cell(1,3))
    container.text="ПРЕЖНИЙ КОНТЕЙНЕР"
    nested=container.add_table(rows=4,cols=nested_columns)
    nested.cell(0,0).text="Работы: СТАРЫЕ РАБОТЫ"
    nested.cell(1,0).text="Фактический объём работ"
    nested.cell(1,1).text="777 м"
    nested.cell(2,0).text="Дата работ: 01.01.2020"
    nested.cell(3,0).text="СТАРАЯ ПОДПИСЬ"
    t.cell(2,0).text="Исходный номер OLD-997"
    t.cell(3,0).text="{{Материал}}"
    other=doc.add_table(rows=1,cols=2)
    other.cell(0,0).text="Чертёж"
    other.cell(0,1).text="OLD-321"
    return doc


def raw(doc):
    buf=io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def xml_text(data):
    with ZipFile(io.BytesIO(data)) as z:
        forms.verify_passive(z)
        root=forms.xml(z.read("word/document.xml"))
    return "\n".join(forms.content(p) for p in root.iter(forms.W+"p"))


class NestedTableSample(unittest.TestCase):
    def test_nested_http_geometry_and_no_old_values(self):
        data=raw(example())
        c=session();p=project(c,"Независимый стенд")
        src=upload(c,p,"Форма осмотра.docx",data,"organization","company","other",confirm=False)
        r=c.post(p+"/command",json={"query":"Подготовь акт технического осмотра","automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        draft=r["project"]["drafts"][0]
        self.assertEqual(draft["activeTemplate"],src["id"])
        self.assertEqual(draft["stage"],"verified",draft["warnings"])
        self.assertTrue(draft["layoutOnly"])
        physical=draft["formFieldMap"]
        self.assertTrue(any(h["canonical"]=="Объём" and h["valueCoordinate"]["table"]==2 for h in physical))
        self.assertTrue(any(h["canonical"]=="Чертёж" and h["valueCoordinate"]["table"]==3 for h in physical))
        self.assertTrue(any(h["canonical"]=="Подписант" and h["confidence"]=="manual" and h["valueCoordinate"]["table"]==1 and h["valueCoordinate"]["cell"]==1 for h in physical))
        self.assertTrue(all(v is None for v in draft["fields"].values()))
        url=p+"/orders/"+draft["id"]
        output=c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(data),shape(output))
        txt=xml_text(output)
        for old in ("УСТАРЕВШИЙ ОБЪЕКТ","ПРЕЖНИЙ КОНТЕЙНЕР","СТАРЫЕ РАБОТЫ","777 м","01.01.2020","СТАРАЯ ПОДПИСЬ","OLD-997","OLD-321"):
            self.assertNotIn(old,txt)
        self.assertIn("Фактический объём работ",txt)
        self.assertNotIn("[уточнить]",txt)
        self.assertEqual(c.get(p+"/docs/"+src["id"]+"/file").content,data)
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            self.assertEqual(z.read("draft.docx"),output)
            self.assertFalse(json.loads(z.read("manifest.json"))["sources"][src["id"]]["originalIncluded"])

    def test_different_nested_geometry_not_equivalent(self):
        q="Подготовь акт технического осмотра"
        a=table_sample.derive(raw(example(nested_columns=2)),q)
        b=table_sample.derive(raw(example(nested_columns=3)),q)
        self.assertIsNotNone(a);self.assertIsNotNone(b)
        self.assertNotEqual(table_sample._shape_signature(a),table_sample._shape_signature(b))
        self.assertIsNone(table_sample._select_equivalent([({"id":"a"},a),({"id":"b"},b)]))

    def test_nested_structure_limits_and_unsafe_relationship(self):
        doc=example()
        node=doc.tables[0].cell(1,1).tables[0].cell(3,1)
        for _ in range(table_sample.MAX_TABLE_DEPTH):
            node=node.add_table(rows=1,cols=1).cell(0,0)
        self.assertIsNone(table_sample.derive(raw(doc),"Подготовь акт технического осмотра"))
        doc=example()
        doc.part.relate_to("https://example.invalid/private",RT.HYPERLINK,is_external=True)
        with self.assertRaises(HTTPException):
            table_sample.derive(raw(doc),"Подготовь акт технического осмотра")

    def test_distinct_title_not_a_match(self):
        self.assertIsNone(table_sample.derive(raw(example("Протокол проверки оборудования")),"Подготовь акт технического осмотра"))


if __name__=="__main__":
    unittest.main()
