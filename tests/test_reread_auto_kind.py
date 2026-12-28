"""Fresh reread corrects only an untouched auto-misclassified design cover."""
import io
import json
import shutil
import sys
import unittest
from hashlib import sha256

from PIL import Image, ImageDraw, ImageFont

from server import documents, reread
from server.extraction import DATA
from server.storage import database
from test_shared_library import project, session, upload


def scan(lines):
    image=Image.new("RGB",(1600,2000),"white")
    font=ImageFont.truetype("arial.ttf" if sys.platform=="win32" else "DejaVuSans.ttf",48)
    draw=ImageDraw.Draw(image)
    for i,line in enumerate(lines):
        draw.text((80,80+i*76),line,font=font,fill="black")
    out=io.BytesIO(); image.save(out,format="PDF",resolution=160)
    return out.getvalue()


class ReadKindCorrection(unittest.TestCase):
    def test_only_explicit_complete_first_page_of_untouched_project_document(self):
        old={"kind":"contract","scope":"project","name":"Договор Н-3.pdf","status":"review"}
        parsed={"lines":[{"ref":"Стр. 1 · 1","text":"Рабочая документация"}],
                "pdf_coverage":{"first":1,"total":3,"completed":3,"incomplete":[]}}
        self.assertEqual(reread.auto_corrected_kind(old,parsed),"design")
        for changed in ({"status":"confirmed"},{"history":[{"kind":"contract"}]},
                        {"previousReading":"old"},{"checked":"old"},{"reviewer":"user"},
                        {"scope":"organization"},{"name":"Договор.txt"},{"kind":"journal"}):
            with self.subTest(changed=changed):
                before={**old,**changed}
                self.assertEqual(reread.auto_corrected_kind(before,parsed),before["kind"])
        for changed in ({"pdf_coverage":{**parsed["pdf_coverage"],"incomplete":[1]}},
                        {"lines":[{"ref":"Стр. 2 · 1","text":"Рабочая документация"}]},
                        {"lines":[{"ref":"Стр. 1 · 1","text":"Предоставить рабочую документацию."}]}):
            with self.subTest(parsed=changed):
                self.assertEqual(reread.auto_corrected_kind(old,{**parsed,**changed}),"contract")

    @unittest.skipUnless(shutil.which("tesseract") and (DATA/"rus.traineddata").exists(),"pinned local Russian OCR required")
    def test_real_reread_reclassifies_old_auto_cover_but_preserves_manual_and_incidental(self):
        c=session(); p=project(c,"Синтетическая рабочая площадка")
        pid=p.rsplit("/",1)[-1]
        raw=scan(["РАБОЧАЯ ДОКУМЕНТАЦИЯ","Договор: И-83","Комплект чертежей АС-12"])
        automatic=upload(c,p,"Договор И-83 - проект.pdf",raw,"project","site","design",confirm=False)
        self.assertEqual(automatic["kind"],"design",automatic["lines"])
        self.assertTrue(documents.design_cover(automatic))
        # Recreate an old version's automatic mistaken classification only;
        # the actual immutable input and native OCR remain real, synthetic.
        with database() as con:
            state=json.loads(con.execute("SELECT state FROM projects WHERE id=?",(pid,)).fetchone()[0])
            next(d for d in state["docs"] if d["id"]==automatic["id"])["kind"]="contract"
            con.execute("UPDATE projects SET state=? WHERE id=?",(json.dumps(state,ensure_ascii=False),pid))
        automatic=c.get(p+"/docs/"+automatic["id"]).raise_for_status().json()
        self.assertEqual(automatic["kind"],"contract")

        def fresh(old,original):
            path=p+"/docs/"+old["id"]
            receipt=c.post(path+"/reread",json={"revision":old["revision"]}).raise_for_status().json()
            job=c.get(path+"/reread/"+receipt["id"]).raise_for_status().json()
            self.assertEqual(job["state"],"completed",job)
            new=c.get(path).raise_for_status().json()
            self.assertEqual(new["status"],"review")
            self.assertNotEqual(new["revision"],old["revision"])
            for key in ("id","name","digest","size","scope","blocks","version"):
                self.assertEqual(new[key],old[key],key)
            self.assertEqual(c.get(path+"/file").raise_for_status().content,original)
            self.assertEqual(new["digest"],sha256(original).hexdigest())
            archived=c.get(path+"/reading-history/"+old["revision"]).raise_for_status().json()["document"]
            self.assertEqual(archived["kind"],old["kind"])
            self.assertEqual(archived["status"],old["status"])
            self.assertEqual(archived.get("history"),old.get("history"))
            return new

        self.assertEqual(fresh(automatic,raw)["kind"],"design")

        # A user explicitly assigned contract type: preserve their decision even
        # when the document title would normally imply design documentation.
        manually=scan(["ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ","Договор: М-61","Синтетический комплект"])
        manual=upload(c,p,"Проект М-61.pdf",manually,"project","site","contract",confirm=True)
        self.assertEqual(manual["kind"],"contract")
        self.assertTrue(documents.design_cover(manual))
        self.assertEqual(fresh(manual,manually)["kind"],"contract")

        incidental=scan(["ДОГОВОР № Р-17","Стороны передают рабочую документацию.","Заказчик: Учебная компания"])
        contract=upload(c,p,"Договор Р-17.pdf",incidental,"project","site","contract",confirm=False)
        self.assertEqual(contract["kind"],"contract")
        self.assertFalse(documents.design_cover(contract))
        self.assertEqual(fresh(contract,incidental)["kind"],"contract")


if __name__=="__main__":
    unittest.main()
