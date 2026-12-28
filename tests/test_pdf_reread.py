"""Persisted incomplete PDFs: selective recovery, evidence, races and real OCR."""
import copy
import io
import json
import shutil
import sys
import time
import unittest
from hashlib import sha256
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from test_shared_library import session, project, upload, promote, grant
from test_structured_documents import native_pdf
from test_pdf_retry import line, fact, item, part
from server import extraction as ex, main, pdf_reread, reread, rag, knowledge
from server.storage import database


def failure_warning(n):
    return f"Стр. {n} · OCR не завершено: проверьте оригинал"


def persisted(raw, total=85, missing=(5, 10, 15), partial=(10,)):
    rows = [line(n) for n in range(1, total + 1)
            if n not in missing or n in partial]
    # Only the first distinct fact per complete page plus partial-page material.
    return dict(name="Синтетический.pdf", digest=sha256(raw).hexdigest(),
                size=len(raw), readerVersion="reread-v1", status="review",
                **part(1, total, total, rows, map(fact, rows), map(item, rows),
                       [row["ref"] for row in rows if ex.pdf_row_page("lines", row) in partial],
                       missing, sorted([failure_warning(n) for n in missing] + [
                           "Стр. 1 · проверьте графику рядом с текстом",
                           "Общее предупреждение",
                           pdf_reread.incomplete_warning(missing)])))


class TargetedReread(unittest.TestCase):
    def test_85_pages_only_explicit_three_old_order_and_partial_proof_preserved(self):
        raw = native_pdf(85)
        old = persisted(raw)
        saved = copy.deepcopy(old)
        calls = []
        progress = []
        recovered5 = line(5)
        old10, new10 = line(10), line(10, 2)

        def worker(ext, data, start, end, timeout):
            self.assertEqual((ext, data, start, timeout),
                             ("pdf", raw, end, ex.PDF_RETRY_WORKER_SECONDS))
            calls.append(start)
            if start == 5:
                return part(5, 5, 85, [recovered5], [fact(recovered5)], [item(recovered5)],
                            [recovered5["ref"]], warnings=["Стр. 5 · проверить скан"])
            if start == 10:
                return part(10, 10, 85, [old10, new10], [fact(old10), fact(new10)],
                            [item(old10), item(new10)], [old10["ref"], new10["ref"]])
            if start == 15:
                raise ValueError("worker failed")
            self.fail(f"Unexpected page: {start}")

        with patch.object(ex, "parse_worker", side_effect=worker):
            result = pdf_reread.retry(old, raw, progress=lambda n, k: progress.append((n, k)))
        self.assertEqual(calls, [5, 10, 15])
        self.assertEqual(progress[0], (0, 3))
        self.assertEqual(progress[-1], (3, 3))
        self.assertEqual(progress, sorted(progress))
        self.assertEqual(result["pdf_coverage"]["incomplete"], [15])
        self.assertEqual(result["layout"], old["layout"])
        self.assertEqual(result["slots"], old["slots"])
        self.assertEqual(old, saved)
        for key in ex.PDF_PAGE_KEYS:
            without = lambda doc: [r for r in doc[key]
                                  if ex.pdf_row_page(key, r) not in (5, 10)]
            self.assertEqual(without(result), without(old), key)
            pages = [ex.pdf_row_page(key, r) for r in result[key]]
            self.assertEqual(pages, sorted(pages), key)
        self.assertIn(old10, result["lines"])
        self.assertIn(fact(old10), result["facts"])
        self.assertIn(item(old10), result["items"])
        self.assertIn(old10["ref"], result["uncertain"])
        self.assertEqual(set(result["warnings"]), {
            failure_warning(15), "Стр. 1 · проверьте графику рядом с текстом",
            "Общее предупреждение", "Стр. 5 · проверить скан",
            pdf_reread.incomplete_warning([15]),
        })
        self.assertTrue(all(f["state"] == "pending" for f in result["facts"]))

    def test_ineligible_snapshot_does_not_launch_page_worker(self):
        raw = native_pdf(85)
        old = persisted(raw)
        mutations = {
            "unknown reader": lambda d: d.update(readerVersion="unknown"),
            "different digest": lambda d: d.update(digest="0"*64),
            "wrong size": lambda d: d.update(size=0),
            "incomplete traversal": lambda d: d["pdf_coverage"].update(completed=84),
            "malformed coverage": lambda d: d["pdf_coverage"].update(incomplete=[5, 5, 10, 15]),
            "out of range": lambda d: d["pdf_coverage"].update(incomplete=[5, 10, 86]),
            "missing list": lambda d: d["pdf_coverage"].pop("incomplete"),
            "no missing pages": lambda d: d["pdf_coverage"].update(incomplete=[]),
            "wrong order": lambda d: d["lines"].reverse(),
            "invalid ref": lambda d: d["lines"][0].update(ref="Стр. 001 · 1"),
            "missing complete page": lambda d: d["lines"].pop(0),
            "unknown shape": lambda d: d.update(layout=[{"ref": "new structure"}]),
            "missing warning": lambda d: d["warnings"].remove(failure_warning(5)),
            "inconsistent coverage warning": lambda d: d["warnings"].remove(
                pdf_reread.incomplete_warning([5, 10, 15])),
            "unknown confirmed provenance": lambda d: d.update(status="confirmed"),
            "manual fact": lambda d: d["facts"][0].update(state="confirmed"),
            "changed fact": lambda d: d["facts"][0].update(value="Not raw"),
            "unbound uncertainty": lambda d: d["uncertain"].append("Стр. 1 · 80"),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                doc = copy.deepcopy(old)
                mutate(doc)
                with patch.object(ex, "parse_worker") as worker:
                    self.assertIsNone(pdf_reread.retry(doc, raw))
                    worker.assert_not_called()

    def test_explicit_retry_after_missing_language_install_and_empty_document(self):
        raw=native_pdf(1)
        old=persisted(raw,total=1,missing=(1,),partial=())
        old["warnings"]=sorted([w for w in old["warnings"] if w!=failure_warning(1)] + [
            "Стр. 1 · OCR не завершено: не установлен русский язык OCR",pdf_reread.EMPTY_WARNING])
        row=line(1)
        with patch.object(ex,"parse_worker",return_value=part(1,1,1,[row],[fact(row)])) as worker:
            result=pdf_reread.retry(old,raw)
        worker.assert_called_once_with("pdf",raw,1,1,timeout=ex.PDF_RETRY_WORKER_SECONDS)
        self.assertEqual(result["pdf_coverage"]["incomplete"],[])
        self.assertNotIn(pdf_reread.EMPTY_WARNING,result["warnings"])
        self.assertIn(row,result["lines"])

    def test_unsafe_worker_replacement_keeps_old_active(self):
        raw = native_pdf(2)
        old = persisted(raw, total=2, missing=(2,), partial=(2,))
        saved = copy.deepcopy(old)
        existing, new = line(2), line(2, 2)
        fresh = part(2, 2, 2, [existing, new], [fact(existing), fact(new)],
                     [item(existing), item(new)], [existing["ref"], new["ref"]])
        for name, mutate in {
            "lost old line": lambda d: d["lines"].__setitem__(0, line(2, 1, "Changed")),
            "lost old certainty reference": lambda d: d["uncertain"].remove(existing["ref"]),
            "new false confirmed state": lambda d: d["facts"][1].update(state="confirmed"),
            "new altered raw": lambda d: d["facts"][1].update(raw="Other"),
            "other physical page": lambda d: d["lines"].append(line(1)),
            "wrong physical count": lambda d: d["pdf_coverage"].update(total=3),
            "missing again": lambda d: d["pdf_coverage"].update(incomplete=[2]),
            "unknown layout": lambda d: d.update(layout=[{"ref":"Old"}]),
            "bad group shape": lambda d: d["facts"][1].update(group=None),
        }.items():
            with self.subTest(name=name):
                bad = copy.deepcopy(fresh)
                mutate(bad)
                with patch.object(ex, "parse_worker", return_value=bad):
                    with self.assertRaises(pdf_reread.NoImprovement):
                        pdf_reread.retry(old, raw)
                self.assertEqual(old, saved)


class TargetedRereadAPI(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.path = project(self.c, "Проверка выборочного чтения")
        self.pid = self.path.rsplit("/", 1)[-1]
        self.owner = sha256(self.c.headers["Authorization"].split()[1].encode()).hexdigest()

    def old_document(self, raw=None, total=3, missing=(2,), confirm=False, scope="project"):
        raw = raw if raw is not None else native_pdf(total)
        known = [line(n) for n in range(1, total + 1) if n not in missing]
        initial = part(1, total, total, known, map(fact, known), map(item, known), [],
                       missing, [failure_warning(n) for n in missing])
        # Suppress initial retry so the persisted state reflects a genuine
        # exhausted initial pass rather than an edited coverage field.
        with patch.object(ex, "parse_worker", side_effect=[
            initial, *[ValueError("initial timeout") for _ in missing]
        ]):
            doc = upload(self.c, self.path, "Синтетический.pdf", raw, scope,
                         "rules" if scope=="knowledge" else "site",
                         "standard" if scope=="knowledge" else "other", confirm=confirm)
        self.assertEqual(doc["pdf_coverage"]["incomplete"], list(missing))
        self.url = self.path + "/docs/" + doc["id"]
        return doc, raw, initial

    def receipt(self, doc):
        return self.c.post(self.url + "/reread", json={"revision":doc["revision"]}).raise_for_status().json()

    def status(self, receipt):
        return self.c.get(self.url + "/reread/" + receipt["id"]).raise_for_status().json()

    def doc(self):
        return self.c.get(self.url).raise_for_status().json()

    def history(self):
        return self.c.get(self.url + "/reading-history").raise_for_status().json()

    def worker_result(self, n=2, total=3):
        row = line(n)
        return part(n, n, total, [row], [fact(row)], [item(row)], [row["ref"]])

    def test_confirmed_history_restores_only_raw_pending_facts_and_revokes(self):
        old, raw, initial = self.old_document(confirm=True, scope="knowledge")
        # A real review edits a value and introduces a manual fact. Neither
        # may appear in the reread revision as if extracted from the PDF.
        self.c.post(self.url + "/review", json={
            "kind":"standard", "scope":"knowledge", "status":"confirmed",
            "version":old["revision"], "facts": [
                {"key":f["key"], "ref":f["ref"], "value":"Ручное значение",
                 "state":"confirmed"} if i == 0 else
                {"key":f["key"],"ref":f["ref"],"value":f["value"],"state":"confirmed"}
                for i,f in enumerate(old["facts"])] +
                [{"key":"Основание","ref":"Вручную","value":"РУЧНОЙ ИСТОЧНИК",
                  "state":"confirmed"}]
        }).raise_for_status()
        old = self.doc()
        shared = promote(self.c, self.path, old, "knowledge", "rules").raise_for_status().json()["id"]
        target = project(self.c, "Получатель старого PDF")
        link = grant(self.c, target, shared, "rules").raise_for_status().json()["granted"]
        self.assertEqual(self.c.get(target+"/docs/"+link).status_code, 200)
        with database() as con:
            con.execute("DELETE FROM local_index WHERE project=? AND doc=?", (self.pid,old["id"]))
            con.execute("DELETE FROM local_vectors WHERE project=? AND doc=?", (self.pid,old["id"]))
            con.execute("INSERT INTO local_index VALUES (?,?,?,?,?)", (self.pid,old["id"],old["revision"],rag.MODEL,1))
            con.execute("INSERT INTO local_vectors VALUES (?,?,?,?)",(self.pid,old["id"],0,b"stale"))
        with knowledge.INDEX_LOCK:
            knowledge.POSTINGS[(self.pid,old["id"],old["revision"])] = ([], {})
        with patch.object(ex,"parse_worker",return_value=self.worker_result()) as worker, \
                patch("server.reread.extract") as full:
            receipt = self.receipt(old)
            full.assert_not_called()
            worker.assert_called_once_with("pdf",raw,2,2,timeout=ex.PDF_RETRY_WORKER_SECONDS)
        state = self.status(receipt)
        self.assertEqual(state["state"], "completed", state)
        self.assertEqual((state["processed"],state["total"]), (1,1))
        fresh = self.doc()
        self.assertEqual(fresh["status"], "review")
        self.assertEqual(fresh["previousReading"], old["revision"])
        self.assertEqual(fresh["facts"], [fact(line(n)) for n in range(1,4)])
        self.assertEqual(fresh["pdf_coverage"]["incomplete"], [])
        self.assertEqual(fresh["uncertain"], [line(2)["ref"]])
        self.assertEqual(fresh["digest"], old["digest"])
        self.assertEqual(self.c.get(self.url+"/file").content, raw)
        archived = self.c.get(self.url+"/reading-history/"+old["revision"]).raise_for_status().json()
        self.assertEqual(archived["document"], old)
        self.assertNotEqual(self.c.get(target+"/docs/"+link).status_code,200)
        with database() as con:
            self.assertFalse(con.execute("SELECT 1 FROM local_index WHERE project=? AND doc=?",(self.pid,old["id"])).fetchone())
            self.assertFalse(con.execute("SELECT 1 FROM local_vectors WHERE project=? AND doc=?",(self.pid,old["id"])).fetchone())
            self.assertTrue(con.execute("SELECT revoked FROM shared_revisions WHERE id=?",(shared,)).fetchone()[0])
        self.assertNotIn((self.pid,old["id"],old["revision"]), knowledge.POSTINGS)

    def test_failed_retry_keeps_revision_history_and_confirmation(self):
        old, raw, _ = self.old_document(confirm=True)
        with patch.object(ex,"parse_worker",side_effect=ValueError("still unavailable")) as worker:
            receipt = self.receipt(old)
            worker.assert_called_once()
        state = self.status(receipt)
        self.assertEqual(state["state"], "failed")
        self.assertIn("не улучшило", state["error"])
        self.assertEqual((state["processed"],state["total"]), (1,1))
        self.assertEqual(self.doc(),old)
        self.assertEqual(self.history(),[])
        self.assertEqual(self.c.get(self.url+"/file").content,raw)

    def test_subsequent_no_improvement_rotates_to_later_missing_pages(self):
        # Seven missing physical pages, one complete. The first six cannot be
        # recovered, but explicit reread must still give page 7 a chance.
        old,raw,_=self.old_document(total=8,missing=tuple(range(1,8)))
        with patch.object(ex,"parse_worker",side_effect=ValueError("No OCR")) as worker:
            first=self.receipt(old)
        self.assertEqual(self.status(first)["state"],"failed")
        self.assertEqual([c.args[2] for c in worker.call_args_list],list(range(1,7)))
        self.assertEqual(self.doc(),old)
        def next_worker(ext,data,start,stop,timeout):
            if start==7:
                return self.worker_result(n=7,total=8)
            raise ValueError("No OCR")
        with patch.object(ex,"parse_worker",side_effect=next_worker) as worker:
            second=self.receipt(old)
        self.assertEqual(self.status(second)["state"],"completed")
        self.assertEqual(worker.call_args_list[0].args[2:4],(7,7))
        self.assertEqual(self.doc()["pdf_coverage"]["incomplete"],list(range(1,7)))
        self.assertEqual(len(self.history()),1)

    def test_duplicate_pending_targeted_receipts_coalesce(self):
        old,raw,_=self.old_document()
        with patch("server.reread.run") as run:
            first=self.receipt(old)
            second=self.receipt(old)
            self.assertEqual(first["id"],second["id"])
            run.assert_called_once()
        with patch.object(ex,"parse_worker",return_value=self.worker_result()) as worker:
            reread.run(self.owner,self.pid,old["id"],first["id"],main.workers,main.edit)
            worker.assert_called_once()
        self.assertEqual(self.status(first)["state"],"completed")
        self.assertEqual(len(self.history()),1)

    def test_cancel_in_worker_discards_recovered_page(self):
        old, raw, _ = self.old_document()
        with patch("server.reread.run"):
            receipt = self.receipt(old)
        def worker(*args, **kwargs):
            cancelled = self.c.delete(self.url+"/reread/"+receipt["id"]).raise_for_status().json()
            self.assertEqual(cancelled["state"],"cancelled")
            return self.worker_result()
        with patch.object(ex,"parse_worker",side_effect=worker) as mock:
            reread.run(self.owner,self.pid,old["id"],receipt["id"],main.workers,main.edit)
            mock.assert_called_once()
        self.assertEqual(self.status(receipt)["state"],"cancelled")
        self.assertEqual(self.doc(),old)
        self.assertEqual(self.history(),[])

    def test_placement_race_discards_targeted_result(self):
        old, raw, _ = self.old_document()
        def worker(*args, **kwargs):
            self.c.post(self.url+"/blocks",json={"blocks":["site","company"]}).raise_for_status()
            return self.worker_result()
        with patch.object(ex,"parse_worker",side_effect=worker):
            receipt = self.receipt(old)
        self.assertEqual(self.status(receipt)["state"],"failed")
        current = self.doc()
        self.assertEqual(current["revision"],old["revision"])
        self.assertEqual(current["lines"],old["lines"])
        self.assertEqual(current["blocks"],["site","company"])
        self.assertEqual(self.history(),[])

    def test_unknown_coverage_falls_back_to_full_real_pdf_reader(self):
        old, raw, _ = self.old_document()
        with database() as con:
            p=json.loads(con.execute("SELECT state FROM projects WHERE id=?",(self.pid,)).fetchone()[0])
            p["docs"][0]["readerVersion"] = "legacy-unknown"
            con.execute("UPDATE projects SET state=? WHERE id=?",(json.dumps(p,ensure_ascii=False),self.pid))
        old = self.doc()
        with patch.object(ex,"parse_worker",wraps=ex.parse_worker) as worker:
            receipt = self.receipt(old)
        state = self.status(receipt)
        self.assertEqual(state["state"],"completed",state)
        self.assertEqual((state["processed"],state["total"]),(3,3))
        self.assertEqual(worker.call_args_list[0].args[:3],("pdf",raw,1))
        self.assertEqual(self.doc()["pdf_coverage"]["incomplete"],[])

    @unittest.skipUnless(shutil.which("tesseract") and (ex.DATA/"rus.traineddata").exists(),
                         "Local OCR required")
    def test_real_six_page_scan_selective_worker_only_recovers_two_pages(self):
        images=[]
        font=ImageFont.truetype("arial.ttf" if sys.platform=="win32" else "DejaVuSans.ttf",50)
        for n in range(1,7):
            img=Image.new("RGB",(1150,500),"white")
            draw=ImageDraw.Draw(img)
            draw.text((55,50),f"Сертификат: ТЕСТ-{900+n}",font=font,fill="black")
            draw.text((55,190),"Проверка участка",font=font,fill="black")
            images.append(img)
        out=io.BytesIO()
        images[0].save(out,"PDF",save_all=True,append_images=images[1:])
        raw=out.getvalue()
        real=ex.parse_worker
        missing=(2,5)
        def first_pass(ext,data,first,stop,**kwargs):
            if first==stop and first in missing:
                raise ValueError("synthetic first attempt failed")
            parsed=real(ext,data,first,stop,**kwargs)
            for key in ex.PDF_PAGE_KEYS:
                parsed[key]=[entry for entry in parsed[key] if ex.pdf_row_page(key,entry) not in missing]
            visited=[n for n in missing if first<=n<=parsed["pdf_coverage"]["completed"]]
            parsed["pdf_coverage"]["incomplete"]=sorted(set(parsed["pdf_coverage"]["incomplete"]+visited))
            parsed["warnings"] += [failure_warning(n) for n in visited]
            return parsed
        with patch.object(ex,"parse_worker",side_effect=first_pass):
            old=upload(self.c,self.path,"Скан.pdf",raw,"project","site","other",confirm=False)
        self.url=self.path+"/docs/"+old["id"]
        self.assertEqual(old["pdf_coverage"]["completed"],6)
        self.assertEqual(old["pdf_coverage"]["incomplete"],[2,5])
        started=time.monotonic()
        with patch.object(ex,"parse_worker",wraps=real) as workers:
            receipt=self.receipt(old)
        elapsed=time.monotonic()-started
        print(f"\nReal targeted OCR: {elapsed:.2f}s; {workers.call_count} workers for 6-page scan")
        self.assertEqual([call.args[2:4] for call in workers.call_args_list],[(2,2),(5,5)])
        self.assertEqual(self.status(receipt)["state"],"completed")
        fresh=self.doc()
        self.assertEqual(fresh["pdf_coverage"]["incomplete"],[])
        for key in ex.PDF_PAGE_KEYS:
            self.assertEqual([r for r in fresh[key] if ex.pdf_row_page(key,r) not in missing],old[key])
        for n in missing:
            self.assertTrue(any(str(900+n) in row["text"] for row in fresh["lines"]
                                if ex.pdf_row_page("lines",row)==n))
        self.assertTrue(all(f["state"]=="pending" for f in fresh["facts"]))
        self.assertEqual(self.c.get(self.url+"/file").content,raw)


if __name__ == "__main__":
    unittest.main()
