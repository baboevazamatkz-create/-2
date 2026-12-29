"""Compatible own-letter class proof must remain current when reused by an AOSR."""
import unittest

import test_letter_addressee as helpers
from test_letter_layout_class import historical
from test_primary_work_request import completed_captions
from test_shared_library import session
from server.storage import database


class AOSRClassProofIntegrity(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask

    def test_nonselected_own_sample_corruption_blocks_aosr_word_and_zip(self):
        if not helpers.extraction_ready():
            self.skipTest("real local raster identity OCR required")
        c=session(); p=self.fresh_root(c)
        first=self.put_root(c,p,"Первый образец письма.docx",historical("ПЕРВЫЙ")[0],"organization")
        second=self.put_root(c,p,"Второй образец письма.docx",historical("ВТОРОЙ",variant=True)[0],"organization")
        self.put_root(c,p,"Договор.txt",(
            "Договор: А-53\nСубподрядчик: ООО «Линия Света»\nПодрядчик: ООО «Условный Контур»"
        ).encode(),"project")
        specimen=self.put_root(c,p,"Форма скрытых работ.docx",completed_captions(
            "Акт освидетельствования скрытых работ",["Подрядчик","Субподрядчик","Наименование скрытых работ"]),"knowledge")
        d=self.ask(c,p,"Составь АОСР на монтаж опор Ф-93")
        self.assertEqual(d["activeTemplate"],specimen["id"],d["warnings"])
        self.assertTrue(d["mappedParticipants"],d["warnings"])
        selected=d["mappedParticipants"]["own"]["doc"]
        self.assertIn(selected,{first["id"],second["id"]})
        # The cached own identity was derived from a compatible group, not a
        # single sample. Corrupt a different member's raw bytes, not metadata.
        meta=c.get(p+"/docs/"+selected).raise_for_status().json()["letterDerived"]
        self.assertEqual({m["doc"] for m in meta["classSelection"]["members"]},{first["id"],second["id"]})
        other=first["id"] if selected==second["id"] else second["id"]
        url=p+"/orders/"+d["id"]
        c.get(url+"/word").raise_for_status(); c.get(url+"/package").raise_for_status()
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=? AND doc=?",(b"synthetic corrupted other sample",p.rsplit("/",1)[-1],other))
        self.assertEqual(c.get(url+"/word").status_code,409)
        self.assertEqual(c.get(url+"/package").status_code,409)


if __name__=="__main__":
    unittest.main()
