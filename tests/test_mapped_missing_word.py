"""Plain unresolved labels in physical mapped Word, exact field IDs in the draft."""
import io
import json
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from server import forms, orchestrator
from server.extraction import ALIASES
from test_derived_grounding import specimen
from test_shared_library import project, session, upload
from test_table_sample import shape


def saved(doc):
    output=io.BytesIO(); doc.save(output); return output.getvalue()


class MappedMissingWord(unittest.TestCase):
    def test_static_cleanup_before_values_and_zero_mapped_slots(self):
        doc=Document()
        doc.add_paragraph("Наименование оборудования: "+forms.MAPPED_STATIC_OLD_MARKER)
        doc.add_paragraph("{{Работы}}")
        doc.add_paragraph("{{Материал}}")
        raw=saved(doc)
        _,slots=forms.inspect_word(raw,ALIASES)
        slots=[s for s in slots if s["key"] in {"Работы","Материал"}]
        self.assertEqual(len(slots),2)
        # A literal supplied value is not interpreted as a template placeholder.
        value="Пользовательское значение "+forms.MAPPED_STATIC_OLD_MARKER
        result=forms.render(raw,{"Работы":{"value":value},"Материал":None},slots,mapped_missing=True)
        paragraphs=[p.text for p in Document(io.BytesIO(result)).paragraphs]
        self.assertEqual(paragraphs,["Наименование оборудования: ",value,""])
        doc=Document(); doc.add_paragraph("Наименование: "+forms.MAPPED_STATIC_OLD_MARKER)
        only=saved(doc)
        no_slots=forms.render(only,{},[],mapped_missing=True)
        self.assertEqual([p.text for p in Document(io.BytesIO(no_slots)).paragraphs],["Наименование: "])

    def test_clean_native_blanks_never_retain_source_values(self):
        doc=Document()
        doc.add_paragraph("Работы: {{Работы}}")
        doc.add_paragraph("Материал: СТАРОЕ ЗНАЧЕНИЕ")
        doc.add_paragraph("Дата: {{Дата работ}}")
        raw=saved(doc)
        _,slots=forms.inspect_word(raw,ALIASES)
        slots=[s for s in slots if s["key"] in {"Работы","Дата работ"}]
        self.assertEqual(len(slots),2)
        # Simulate a verified derived field covering an old specimen value.
        slots.append({"part":"word/document.xml","paragraph":2,"key":"Материал","start":len("Материал: "),"raw":"СТАРОЕ ЗНАЧЕНИЕ"})
        clean=forms.render(raw,{"Работы":{"value":"Монтаж рам"}},slots,blank_missing={s["key"] for s in slots})
        self.assertEqual([p.text for p in Document(io.BytesIO(clean)).paragraphs],
                         ["Работы: Монтаж рам","Материал: ","Дата: "])
        self.assertEqual(shape(raw),shape(clean))

    def test_policy_invalidates_old_artifact_and_keeps_precise_manifest_missing(self):
        c=session(); p=project(c,"Проверка печати формы")
        raw=specimen("Акт освидетельствования скрытых работ")
        source=upload(c,p,"Собственная форма.docx",raw,"organization","company","other",confirm=False)
        query="Подготовь АОСР на устройство утепления"
        def ask():
            result=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
            return next(d for d in result["project"]["drafts"] if d["id"]==result["result"]["draft"])
        with patch.object(orchestrator,"MAPPED_MISSING_POLICY","older-test-policy"):
            old=ask()
            oldurl=p+"/orders/"+old["id"]
            c.get(oldurl+"/word").raise_for_status()
        self.assertEqual(c.get(oldurl+"/word").status_code,409)
        current=ask()
        self.assertEqual(current["activeTemplate"],source["id"],current["warnings"])
        self.assertNotEqual(current["basis"],old["basis"])
        url=p+"/orders/"+current["id"]
        word=c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(raw))
        self.assertEqual(c.get(p+"/docs/"+source["id"]+"/file").content,raw)
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            visible="\n".join(forms.content(p) for p in ps)
            self.assertNotIn("⟦",visible)
            self.assertNotIn("СТАРЫЕ ДАННЫЕ",visible)
            self.assertNotIn("{{",visible)
            for hint in current["formFieldMap"]:
                key=hint["field"]
                if current["fields"].get(key) is None and key not in current.get("mappedPlan",{}).get("slots",{}):
                    para=forms.content(ps[hint["outputSlot"]["paragraph"]-1])
                    self.assertNotIn(forms.MAPPED_MISSING_MARKER,para,key)
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(z.read("draft.docx"),word)
            self.assertEqual(manifest["missing"],current["missing"])
            self.assertIn("Объём — факт",manifest["missing"])
            self.assertIsNone(manifest["fields"]["Объём — факт"])
            self.assertEqual(manifest["formFieldMap"],current["formFieldMap"])


if __name__=="__main__":
    unittest.main()
