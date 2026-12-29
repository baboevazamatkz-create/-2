"""Native estimate proof remains digest-bound and is refreshed by a real reread."""
import io
import json
import unittest
from zipfile import ZipFile
from hashlib import sha256

from test_derived_grounding import specimen
from test_native_estimate_grid import estimate,work
from test_shared_library import project,session,upload


class EstimateRereadIntegration(unittest.TestCase):
    def test_reextract_native_estimate_proof_and_invalidate_old_word(self):
        c=session(); p=project(c,"Независимая проверка новой редакции сметы")
        form=upload(c,p,"Бланк акта.docx",specimen("Акт освидетельствования скрытых работ"),
                    "knowledge","rules","other",confirm=False)
        raw=estimate([["Раздел 4. Шумоизоляция (Ш-81)"],
                      work(1,"Монтаж шумопоглощающих плит",0.172,"100 м2"),
                      work(2,"Монтаж шумопоглощающих плит",9.9,"м2",code="ФССЦ-01-02-0123")])
        old=upload(c,p,"Сметная ведомость.xlsx",raw,"project","site","estimate",confirm=False)
        self.assertTrue(old["native_estimate"]["complete"])
        path=p+"/docs/"+old["id"]
        query="Подготовь АОСР на монтаж шумопоглощающих плит Ш-81"

        def create():
            r=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
            self.assertEqual(r["result"]["kind"],"draft",r["result"])
            d=next(x for x in r["project"]["drafts"] if x["id"]==r["result"]["draft"])
            self.assertEqual(d["activeTemplate"],form["id"],d["warnings"])
            self.assertEqual(d["mappedPlan"]["slots"]["Объём — проект"]["value"],"17,2 м²")
            self.assertIsNone(d["fields"]["Объём — факт"])
            url=p+"/orders/"+d["id"]
            word=c.get(url+"/word").raise_for_status().content
            with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
                self.assertEqual(z.read("draft.docx"),word)
                m=json.loads(z.read("manifest.json"))
                self.assertEqual(m["mappedPlan"],d["mappedPlan"])
            return d,url

        before,oldurl=create()
        receipt=c.post(path+"/reread",json={"revision":old["revision"]}).raise_for_status().json()
        status=c.get(path+"/reread/"+receipt["id"]).raise_for_status().json()
        self.assertEqual(status["state"],"completed",status)
        fresh=c.get(path).raise_for_status().json()
        self.assertEqual(fresh["previousReading"],old["revision"])
        self.assertNotEqual(fresh["revision"],old["revision"])
        self.assertEqual(fresh["native_estimate"],old["native_estimate"])
        self.assertEqual(fresh["status"],"review")
        self.assertEqual(fresh["digest"],sha256(raw).hexdigest())
        self.assertEqual(c.get(path+"/file").content,raw)
        historical=c.get(path+"/reading-history/"+old["revision"]).raise_for_status().json()["document"]
        self.assertEqual(historical["native_estimate"],old["native_estimate"])
        self.assertEqual(c.get(oldurl+"/word").status_code,409)
        self.assertEqual(c.get(oldurl+"/package").status_code,409)
        after,_=create()
        oldrefs=before["mappedPlan"]["slots"]["Объём — проект"]["references"]
        newrefs=after["mappedPlan"]["slots"]["Объём — проект"]["references"]
        self.assertEqual({r["revision"] for r in oldrefs},{old["revision"]})
        self.assertEqual({r["revision"] for r in newrefs},{fresh["revision"]})
        self.assertEqual({r["proofPolicy"] for r in newrefs},{"native-estimate-grid-v1"})


if __name__=="__main__":
    unittest.main()
