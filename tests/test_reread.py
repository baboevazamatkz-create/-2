"""Independent HTTP holdouts for old extraction, race, cancellation and grants."""
import io
import json
import unittest
from hashlib import sha256
from unittest.mock import patch
from docx import Document
from fastapi import HTTPException

from test_shared_library import session,project,upload,promote,grant,snapshot
from server import main,reread,rag,knowledge
from server.storage import database


def hidden_word(secret):
    d=Document()
    d.add_paragraph("Контрольный видимый текст")
    p=d.add_paragraph(secret)
    p.runs[0].font.hidden=True
    out=io.BytesIO();d.save(out)
    return out.getvalue()


class RereadHoldouts(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.path=project(self.c,"Проверка повторного чтения")
        self.pid=self.path.rsplit("/",1)[-1]
        self.owner=sha256(self.c.headers["Authorization"].split()[1].encode()).hexdigest()

    def get_doc(self,doc):
        return self.c.get(self.path+"/docs/"+doc).raise_for_status().json()

    def start(self,d):
        return self.c.post(self.path+"/docs/"+d["id"]+"/reread",json={"revision":d["revision"]})

    def status(self,d,j):
        return self.c.get(self.path+"/docs/"+d["id"]+"/reread/"+j).raise_for_status().json()

    def test_legacy_hidden_source_reread_revokes_and_archives(self):
        secret="СТАРОЕ-СКРЫТОЕ-СВЕДЕНИЕ"
        raw=hidden_word(secret)
        d=upload(self.c,self.path,"Регламент.docx",raw,"knowledge","rules","standard")
        # Recreate only the obsolete extracted state of an older installation;
        # the underlying synthetic hidden DOCX remains unchanged.
        with database() as con:
            p=json.loads(con.execute("SELECT state FROM projects WHERE id=?",(self.pid,)).fetchone()[0])
            old=next(x for x in p["docs"] if x["id"]==d["id"])
            old.update(lines=[{"ref":"Абзац 2","text":secret}],
                       facts=[{"ref":"Абзац 2","key":"Требуется","value":secret,"raw":secret,"state":"confirmed","group":""}],
                       warnings=[],uncertain=[],ocr=False)
            old.pop("readerVersion",None)
            con.execute("UPDATE projects SET state=? WHERE id=?",(json.dumps(p,ensure_ascii=False),self.pid))
            # The real E5 may already have indexed the confirmed upload.
            # Replace those test-only vectors with the simulated stale edition.
            con.execute("DELETE FROM local_vectors WHERE project=? AND doc=?",(self.pid,d["id"]))
            con.execute("DELETE FROM local_index WHERE project=? AND doc=?",(self.pid,d["id"]))
            con.execute("INSERT INTO local_index VALUES (?,?,?,?,?)",(self.pid,d["id"],d["revision"],rag.MODEL,1))
            con.execute("INSERT INTO local_vectors VALUES (?,?,?,?)",(self.pid,d["id"],0,b"stale"))
        d=self.get_doc(d["id"])
        rev=promote(self.c,self.path,d,"knowledge","rules").raise_for_status().json()["id"]
        target=project(self.c,"Получатель старой редакции")
        link=grant(self.c,target,rev,"rules").raise_for_status().json()["granted"]
        self.assertEqual(self.c.get(target+"/docs/"+link).status_code,200)
        with knowledge.INDEX_LOCK:
            knowledge.POSTINGS[(self.pid,d["id"],d["revision"])]=([], {})
        receipt=self.start(d).raise_for_status().json()
        self.assertEqual(receipt["state"],"queued")
        j=self.status(d,receipt["id"])
        self.assertEqual(j["state"],"completed",j)
        fresh=self.get_doc(d["id"])
        self.assertEqual(fresh["status"],"review")
        self.assertNotEqual(fresh["revision"],d["revision"])
        self.assertEqual(fresh["previousReading"],d["revision"])
        self.assertEqual(fresh["digest"],d["digest"])
        self.assertEqual(fresh["blocks"],d["blocks"])
        self.assertNotIn(secret,str(fresh["lines"])+str(fresh["facts"]))
        self.assertTrue(any("скрытый" in w for w in fresh["warnings"]))
        self.assertEqual(self.c.get(self.path+"/docs/"+d["id"]+"/file").content,raw)
        history=self.c.get(self.path+"/docs/"+d["id"]+"/reading-history").raise_for_status().json()
        self.assertEqual(len(history),1)
        archived=self.c.get(self.path+"/docs/"+d["id"]+"/reading-history/"+d["revision"]).raise_for_status().json()
        self.assertTrue(archived["historical"])
        self.assertIn(secret,str(archived["document"]["facts"]))
        self.assertEqual(session().get(self.path+"/docs/"+d["id"]+"/reading-history").status_code,404)
        self.assertNotEqual(self.c.get(target+"/docs/"+link).status_code,200)
        with database() as con:
            self.assertFalse(con.execute("SELECT 1 FROM local_index WHERE project=? AND doc=?",(self.pid,d["id"])).fetchone())
            self.assertFalse(con.execute("SELECT 1 FROM local_vectors WHERE project=? AND doc=?",(self.pid,d["id"])).fetchone())
            self.assertTrue(con.execute("SELECT revoked FROM shared_revisions WHERE id=?",(rev,)).fetchone()[0])
        self.assertNotIn((self.pid,d["id"],d["revision"]),knowledge.POSTINGS)
        self.assertEqual(self.start(d).status_code,409)

    def test_reread_replaces_visibility_proof_instead_of_reusing_it(self):
        d = Document(); d.add_paragraph("Договор: ПРОВЕРКА-55")
        buffer = io.BytesIO(); d.save(buffer); raw = buffer.getvalue()
        old = upload(self.c,self.path,"Договор.docx",raw,"project","site","contract",confirm=False)
        self.assertTrue(old.get("provisional_visibility"))
        from server.extraction import extract as genuine
        def less_certain(name,original,progress):
            parsed = genuine(name,original,progress=progress)
            parsed.pop("provisional_visibility",None)
            return parsed
        with patch("server.reread.extract",side_effect=less_certain):
            receipt = self.start(old).raise_for_status().json()
        self.assertEqual(self.status(old,receipt["id"])["state"],"completed")
        fresh = self.get_doc(old["id"])
        self.assertNotIn("provisional_visibility",fresh)
        receipt = self.start(fresh).raise_for_status().json()
        self.assertEqual(self.status(fresh,receipt["id"])["state"],"completed")
        latest = self.get_doc(old["id"])
        self.assertNotEqual(fresh["revision"],latest["revision"])
        self.assertEqual(latest.get("provisional_visibility"),old["provisional_visibility"])
        self.assertEqual(self.c.get(self.path+"/docs/"+old["id"]+"/file").content,raw)

    def test_failure_keeps_original_revision_and_history_empty(self):
        raw=b"Document: old content"
        d=upload(self.c,self.path,"source.txt",raw,"project","site","other")
        with patch("server.reread.extract",side_effect=HTTPException(400,"Синтетический отказ")):
            receipt=self.start(d).raise_for_status().json()
        j=self.status(d,receipt["id"])
        self.assertEqual(j["state"],"failed",j)
        self.assertEqual(self.get_doc(d["id"]),d)
        self.assertEqual(self.c.get(self.path+"/docs/"+d["id"]+"/file").content,raw)
        self.assertEqual(self.c.get(self.path+"/docs/"+d["id"]+"/reading-history").json(),[])

    def test_cancel_and_duplicate_pending_receipt_no_commit(self):
        d=upload(self.c,self.path,"source.txt",b"Document: data","project","site","other")
        # Hold scheduling at receipt boundary; HTTP calls remain real.
        with patch("server.reread.run") as run:
            one=self.start(d).raise_for_status().json()
            two=self.start(d).raise_for_status().json()
            self.assertEqual(one["id"],two["id"])
            run.assert_called_once()
        self.assertEqual(self.c.delete(self.path+"/docs/"+d["id"]+"/reread/"+one["id"]).raise_for_status().json()["state"],"cancelled")
        with patch("server.reread.extract") as extract:
            reread.run(self.owner,self.pid,d["id"],one["id"],main.workers,main.edit)
            extract.assert_not_called()
        self.assertEqual(self.get_doc(d["id"]),d)
        self.assertEqual(self.c.get(self.path+"/docs/"+d["id"]+"/reading-history").json(),[])

    def test_placement_race_does_not_overwrite_new_work(self):
        d=upload(self.c,self.path,"source.txt",b"Document: data","project","site","other")
        from server.extraction import extract as genuine
        def race(name,original,progress):
            self.c.post(self.path+"/docs/"+d["id"]+"/blocks",json={"blocks":["site","company"]}).raise_for_status()
            return genuine(name,original,progress=progress)
        with patch("server.reread.extract",side_effect=race):
            receipt=self.start(d).raise_for_status().json()
        j=self.status(d,receipt["id"])
        self.assertEqual(j["state"],"failed")
        self.assertEqual(self.get_doc(d["id"])["revision"],d["revision"])
        self.assertEqual(self.get_doc(d["id"])["blocks"],["site","company"])
        self.assertEqual(self.c.get(self.path+"/docs/"+d["id"]+"/reading-history").json(),[])
