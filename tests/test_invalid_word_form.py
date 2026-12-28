"""Unreadable passive XML parts cannot become a template or crash selection."""
import io
import unittest
from zipfile import ZipFile

from fastapi import HTTPException

from server import forms, letter_sample
import test_letter_addressee as helpers
from test_primary_work_request import completed_captions
from test_shared_library import session


def damaged(raw):
    out=io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as original, ZipFile(out,"w") as target:
        for part in original.infolist():
            target.writestr(part,original.read(part))
        # Not referenced by the document body. Ordinary extraction can read
        # the visible text but strict form verification must reject it.
        target.writestr("word/orphan.xml",b'<root unknown:val="1"/>')
    return out.getvalue()


class InvalidWordForm(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root

    def assert_blocked(self,c,p,query):
        r=c.post(p+"/command",json={"query":query,"automatic":True})
        self.assertLess(r.status_code,500,r.text)
        if r.status_code==200:
            out=r.json()
            self.assertEqual(out["result"]["kind"],"clarify",out["result"])
            self.assertFalse(out["project"]["drafts"])

    def test_invalid_xml_is_controlled_and_readable_upload_preserved(self):
        c=session();p=self.fresh_root(c)
        raw=helpers.branded_letter();bad=damaged(raw)
        with ZipFile(io.BytesIO(bad)) as z:
            with self.assertRaises(HTTPException) as raised:
                forms.verify_passive(z)
            self.assertEqual(raised.exception.status_code,409)
        self.assertIsNone(letter_sample.safe_inspect(bad))
        self.assertEqual(letter_sample.raw_letter_state(bad),"ambiguous")
        valid=self.put_root(c,p,"Иной образец письма.docx",raw,"organization")
        corrupt=self.put_root(c,p,"Повреждённый образец.docx",bad,"organization")
        self.assertTrue(corrupt["lines"])
        self.assert_blocked(c,p,"Составь письмо заказчику о переносе допуска")
        self.assert_blocked(c,p,"Составь письмо заказчику по файлу Повреждённый образец.docx")
        for doc,content in ((valid,raw),(corrupt,bad)):
            self.assertEqual(c.get(p+"/docs/"+doc["id"]+"/file").raise_for_status().content,content)

    def test_malformed_plausible_act_blocks_unsafe_fallback(self):
        c=session();p=self.fresh_root(c)
        raw=completed_captions("Акт освидетельствования скрытых работ",["Наименование скрытых работ","Подрядчик"])
        bad=damaged(raw)
        good_doc=self.put_root(c,p,"Акт пригодный.docx",raw,"organization")
        bad_doc=self.put_root(c,p,"Акт повреждённый.docx",bad,"organization")
        self.assertTrue(bad_doc["lines"])
        self.assert_blocked(c,p,"Составь АОСР на монтаж оборудования М-18")
        self.assert_blocked(c,p,"Составь АОСР по файлу Акт повреждённый.docx на монтаж оборудования М-18")
        for doc,content in ((good_doc,raw),(bad_doc,bad)):
            self.assertEqual(c.get(p+"/docs/"+doc["id"]+"/file").raise_for_status().content,content)


if __name__=="__main__":
    unittest.main()
