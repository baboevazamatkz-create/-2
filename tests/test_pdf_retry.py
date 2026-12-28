"""Bounded page-local PDF retry: synthetic workers, physical references, real OCR."""
import copy
import io
import shutil
import sys
import unittest
from hashlib import sha256
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from server import extraction as ex


def line(n, index=1, text=None):
    return {"ref": f"Стр. {n} · {index}", "text": text or f"Сертификат: ТЕСТ-{n}-{index}"}


def fact(row):
    return {"ref": row["ref"], "key": "Сертификат", "value": row["text"],
            "raw": row["text"], "state": "pending", "group": row["ref"]}


def item(row):
    return {"ref": row["ref"], "name": row["text"], "unit": "шт", "qty": "1"}


def part(first, last, total, lines=(), facts=(), items=(), uncertain=(), incomplete=(), warnings=()):
    return {
        "pdf_coverage": dict(total=total, first=first, completed=last, incomplete=list(incomplete)),
        "lines": list(lines), "facts": list(facts), "items": list(items),
        "uncertain": list(uncertain), "layout": [], "slots": [],
        "ocr": True, "warnings": list(warnings),
    }


class PDFRetry(unittest.TestCase):
    def test_recover_only_missed_pages_order_atomic_rows_and_warnings(self):
        # First batch's last page is empty; page 5 preserves native/partial
        # text and exact uncertain refs. The last document page fails again.
        raw = b"synthetic bytes supplied to each isolated worker"
        base = sha256(raw).digest()
        first_rows = [line(n) for n in range(1, 8)]
        second_rows = [line(9)]
        existing5 = first_rows[4]
        new5 = line(5, 2)
        new8 = line(8)
        old_warning = "Стр. 5 · смешанная страница: текст и OCR графики, сверьте оригинал"
        retained = "Общее предупреждение"
        calls = []

        def worker(ext, data, first, stop, **kwargs):
            self.assertEqual((ext, sha256(data).digest()), ("pdf", base))
            calls.append((first, stop))
            if calls[-1] == (1, 8):
                return part(1, 8, 10, first_rows, map(fact, first_rows), [item(existing5)],
                            [existing5["ref"]], [5, 8],
                            ["Стр. 5 · OCR не завершено: проверьте оригинал", old_warning,
                             "Стр. 8 · текст не распознан", retained])
            if calls[-1] == (9, 10):
                return part(9, 10, 10, second_rows, map(fact, second_rows), incomplete=[10],
                            warnings=["Стр. 10 · не выполнено OCR: исчерпан лимит распознавания страницы"])
            if calls[-1] == (5, 5):
                return part(5, 5, 10, [existing5, new5], [fact(existing5), fact(new5)],
                            [item(existing5), item(new5)], [existing5["ref"], new5["ref"]],
                            warnings=["Стр. 5 · проверьте графику рядом с текстом"])
            if calls[-1] == (8, 8):
                return part(8, 8, 10, [new8], [fact(new8)])
            if calls[-1] == (10, 10):
                raise ValueError("synthetic worker timed out")
            self.fail(calls)

        checkpoints = []
        with patch.object(ex, "parse_worker", side_effect=worker):
            result = ex.extract_pdf(raw, progress=lambda n, total: checkpoints.append((n, total)))
        self.assertEqual(calls, [(1, 8), (9, 10), (5, 5), (8, 8), (10, 10)])
        self.assertEqual(result["pdf_coverage"], dict(first=1, total=10, completed=10, incomplete=[10]))
        ordered = first_rows[:5] + [new5] + first_rows[5:] + [new8] + second_rows
        self.assertEqual(result["lines"], ordered)
        self.assertEqual(result["facts"], list(map(fact, ordered)))
        self.assertEqual(result["items"], [item(existing5), item(new5)])
        self.assertEqual(result["uncertain"], [existing5["ref"], new5["ref"]])
        self.assertTrue(result["ocr"])
        self.assertEqual(len({r["ref"] for r in result["lines"]}), len(ordered))
        self.assertEqual(len({r["ref"] for r in result["facts"]}), len(ordered))
        self.assertTrue(all(f["state"] == "pending" for f in result["facts"]))
        self.assertIn(old_warning, result["warnings"])
        self.assertIn(retained, result["warnings"])
        self.assertIn("Стр. 5 · проверьте графику рядом с текстом", result["warnings"])
        self.assertIn("Стр. 10 · не выполнено OCR: исчерпан лимит распознавания страницы", result["warnings"])
        self.assertIn("PDF: неполное распознавание страниц 10. Сверьте оригинал.", result["warnings"])
        self.assertFalse(any(w.startswith("Стр. 5 · OCR не завершено") or w.startswith("Стр. 8 · текст не распознан") for w in result["warnings"]))
        self.assertEqual(sha256(raw).digest(), base)
        self.assertEqual(checkpoints[:2], [(8, 10), (10, 10)])
        self.assertTrue(all(x == (10, 10) for x in checkpoints[2:]))

    def test_retry_rejects_partial_or_inconsistent_and_keeps_initial_page(self):
        old = line(1, 1)
        new = line(1, 2)
        initial = part(1, 1, 1, [old], [fact(old)], [item(old)], [old["ref"]], [1],
                       ["Стр. 1 · OCR не завершено: проверьте оригинал"])
        complete = part(1, 1, 1, [old, new], [fact(old), fact(new)], [item(old)],
                        [old["ref"], new["ref"]])
        cases = {
            "coverage says incomplete": lambda p: p["pdf_coverage"].update(incomplete=[1]),
            "other physical page": lambda p: p["lines"].append(line(2)),
            "nothing added": lambda p: p.update(lines=[old], facts=[fact(old)]),
            "old line changed": lambda p: p["lines"].__setitem__(0, line(1, 1, "unverified replacement")),
            "old fact lost": lambda p: p.update(facts=[fact(new)]),
            "old item lost": lambda p: p.update(items=[]),
            "old uncertainty lost": lambda p: p.update(uncertain=[new["ref"]]),
            "duplicate line references": lambda p: p["lines"].append(new),
            "untrusted confirmed fact": lambda p: p["facts"][1].update(state="confirmed"),
            "other page group": lambda p: p["facts"][1].update(group="Стр. 2 · 1"),
            "partial coverage warning": lambda p: p.update(warnings=["PDF прочитан частично"]),
            "failed OCR despite coverage": lambda p: p.update(warnings=["Стр. 1 · OCR не завершено: проверьте оригинал"]),
            "another page warning": lambda p: p.update(warnings=["Стр. 2 · предупреждение"]),
            "invalid missing field": lambda p: p.pop("ocr"),
            "invalid total": lambda p: p["pdf_coverage"].update(total=2),
        }
        for reason, change in cases.items():
            with self.subTest(reason=reason):
                candidate = copy.deepcopy(complete)
                change(candidate)
                with patch.object(ex, "parse_worker", side_effect=[initial, candidate]) as worker:
                    result = ex.extract_pdf(b"synthetic")
                self.assertEqual(worker.call_count, 2)
                for key in ex.PDF_PAGE_KEYS:
                    self.assertEqual(result[key], initial[key])
                self.assertEqual(result["pdf_coverage"]["incomplete"], [1])
                self.assertIn(initial["warnings"][0], result["warnings"])
        with patch.object(ex, "parse_worker", side_effect=[initial, OSError("cannot launch parser")]):
            result = ex.extract_pdf(b"synthetic")
        self.assertEqual(result["lines"], initial["lines"])
        self.assertEqual(result["pdf_coverage"]["incomplete"], [1])

    def test_retry_respects_aggregate_caps_without_dropping_existing_facts(self):
        initial_row = line(1)
        new = line(1, 2)
        for cap, value, initial_facts, fresh_facts, initial_items, fresh_items in (
                ("PDF_TOTAL_TEXT_CHARS", len(initial_row["text"]), [fact(initial_row)], [fact(initial_row), fact(new)], [], []),
                ("PDF_TOTAL_TEXT_LINES", 1, [], [], [], []),
                ("PDF_TOTAL_TEXT_LINES", 20000, [fact(initial_row)] * 250, [fact(initial_row)] * 250 + [fact(new)], [], []),
                ("PDF_TOTAL_TEXT_LINES", 20000, [], [], [item(initial_row)] * 1000, [item(initial_row)] * 1000 + [item(new)])):
            with self.subTest(cap=cap, value=value, facts=len(initial_facts), items=len(initial_items)):
                initial = part(1, 1, 1, [initial_row], initial_facts, initial_items,
                               incomplete=[1], warnings=["Стр. 1 · OCR не завершено: проверьте оригинал"])
                candidate = part(1, 1, 1, [initial_row, new], fresh_facts, fresh_items)
                with patch.object(ex, cap, value), patch.object(ex, "parse_worker", side_effect=[initial, candidate]):
                    result = ex.extract_pdf(b"synthetic")
                self.assertEqual(result["pdf_coverage"]["incomplete"], [1])
                self.assertEqual(result["lines"], initial["lines"])
                self.assertEqual(result["facts"], initial_facts)
                self.assertEqual(result["items"], initial_items)
                self.assertIn(initial["warnings"][0], result["warnings"])

    def test_retry_count_and_global_deadline_keep_unrecovered_pages(self):
        initial = part(1, 8, 8, incomplete=range(1, 9),
                       warnings=[f"Стр. {n} · OCR не завершено: проверьте оригинал" for n in range(1, 9)])
        recovered = lambda n: part(n, n, 8, [line(n)], [fact(line(n))])
        with patch.object(ex, "PDF_RETRY_MAX_PAGES", 2), patch.object(
                ex, "parse_worker", side_effect=[initial, recovered(1), recovered(2)]) as worker:
            result = ex.extract_pdf(b"synthetic")
        self.assertEqual(worker.call_count, 3)
        self.assertEqual(result["pdf_coverage"]["incomplete"], list(range(3, 9)))
        self.assertEqual(result["lines"], [line(1), line(2)])

        clock = [0.0]
        calls = []
        def expired(ext, data, first, stop, timeout):
            calls.append((first, stop, timeout))
            if len(calls) == 1:
                clock[0] = 55
                return initial
            clock[0] = 59.9
            return recovered(first)
        with patch.object(ex, "PDF_GLOBAL_SECONDS", 60), patch.object(ex.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(ex, "parse_worker", side_effect=expired):
            result = ex.extract_pdf(b"synthetic")
        # No optional worker is started without its complete timeout inside
        # the existing deadline, so we cannot kill its parent before OCR exits.
        self.assertEqual(calls, [(1, 8, 60)])
        self.assertEqual(result["pdf_coverage"]["incomplete"], list(range(1, 9)))
        self.assertEqual(result["pdf_coverage"]["completed"], 8)
        self.assertEqual(result["lines"], [])

        clock[0] = 0
        calls.clear()
        def slow_retry(ext, data, first, stop, timeout):
            calls.append((first, stop, timeout))
            if len(calls) == 1:
                return initial
            clock[0] = 45.1  # worker + result transfer took its whole allowance
            return recovered(first)
        with patch.object(ex.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(ex, "parse_worker", side_effect=slow_retry):
            result = ex.extract_pdf(b"synthetic")
        self.assertEqual(calls, [(1, 8, 60), (1, 1, ex.PDF_RETRY_WORKER_SECONDS)])
        self.assertEqual(result["pdf_coverage"]["incomplete"], list(range(2, 9)))

    def test_repeated_batch_end_timeouts_recover_only_three_pages(self):
        # A worker can stop before the requested end because its OCR deadline
        # is inherited by each page. Repeat that shape across three batches.
        span = 5
        total = span * 3
        missed = list(range(span, total + 1, span))
        calls = []

        def worker(ext, data, first, stop, **kwargs):
            calls.append((first, stop))
            if first == stop and first in missed:
                r = line(first)
                return part(first, first, total, [r], [fact(r)])
            end = min(first + span - 1, total)
            self.assertIn(end, missed)
            rows = [line(n) for n in range(first, end)]
            return part(first, end, total, rows, map(fact, rows), incomplete=[end],
                        warnings=[f"Стр. {end} · OCR не завершено: проверьте оригинал"])
        with patch.object(ex, "parse_worker", side_effect=worker):
            result = ex.extract_pdf(b"synthetic")
        self.assertEqual(calls, [(1, 8), (6, 13), (11, 15)] + [(n, n) for n in missed])
        self.assertEqual(result["pdf_coverage"], dict(total=total, first=1, completed=total, incomplete=[]))
        self.assertEqual(result["lines"], [line(n) for n in range(1, total + 1)])
        self.assertEqual(result["facts"], [fact(line(n)) for n in range(1, total + 1)])
        self.assertFalse(any("OCR не завершено" in w or "неполное распознавание" in w for w in result["warnings"]))

    def test_api_reread_recovery_keeps_original_and_historical_incomplete_revision(self):
        from test_shared_library import session, project, upload
        from test_structured_documents import native_pdf
        from server.reread import READER_VERSION
        c = session()
        path = project(c, "Проверка повторного чтения страниц")
        raw = native_pdf(2)
        digest = sha256(raw).hexdigest()
        existing = line(1)
        recovered = line(2)
        initial = part(1, 2, 2, [existing], [fact(existing)], incomplete=[2],
                       warnings=["Стр. 2 · OCR не завершено: проверьте оригинал"])
        failed_retry = part(2, 2, 2, incomplete=[2], warnings=["Стр. 2 · текст не распознан"])
        successful_retry = part(2, 2, 2, [recovered], [fact(recovered)], uncertain=[recovered["ref"]])
        with patch.object(ex, "parse_worker", side_effect=[initial, failed_retry]):
            old = upload(c, path, "synthetic.pdf", raw, "project", "site", "other", confirm=False)
        self.assertEqual(old["pdf_coverage"]["incomplete"], [2])
        self.assertEqual(old["status"], "review")
        self.assertEqual(old["digest"], digest)
        url = path + "/docs/" + old["id"]
        with patch.object(ex, "parse_worker", side_effect=[successful_retry]) as worker:
            job = c.post(url + "/reread", json={"revision": old["revision"]}).raise_for_status().json()
        worker.assert_called_once_with("pdf", raw, 2, 2, timeout=ex.PDF_RETRY_WORKER_SECONDS)
        state = c.get(url + "/reread/" + job["id"]).raise_for_status().json()
        self.assertEqual(state["state"], "completed", state)
        self.assertEqual((state["processed"], state["total"]), (1, 1))
        fresh = c.get(url).raise_for_status().json()
        self.assertNotEqual(fresh["revision"], old["revision"])
        self.assertEqual(fresh["previousReading"], old["revision"])
        self.assertEqual(fresh["readerVersion"], READER_VERSION)
        self.assertEqual(fresh["pdf_coverage"]["incomplete"], [])
        self.assertEqual(fresh["lines"], [existing, recovered])
        self.assertEqual(fresh["uncertain"], [recovered["ref"]])
        self.assertEqual(fresh["status"], "review")
        self.assertTrue(all(f["state"] == "pending" for f in fresh["facts"]))
        self.assertEqual(fresh["digest"], digest)
        self.assertEqual(c.get(url + "/file").raise_for_status().content, raw)
        old_receipt = c.get(url + "/reading-history/" + old["revision"]).raise_for_status().json()
        self.assertTrue(old_receipt["historical"])
        self.assertEqual(old_receipt["document"]["pdf_coverage"]["incomplete"], [2])

    def test_retry_preserves_partial_unvisited_pages_and_cancellation(self):
        initial = part(1, 8, 12, [line(n) for n in range(1, 8)], incomplete=[8],
                       warnings=["Стр. 8 · OCR не завершено: проверьте оригинал"])
        recovered = part(8, 8, 12, [line(8)])
        with patch.object(ex, "parse_worker", side_effect=[initial, ValueError("main worker stopped"), recovered]):
            result = ex.extract_pdf(b"synthetic")
        self.assertEqual(result["pdf_coverage"], dict(total=12, first=1, completed=8, incomplete=[]))
        self.assertTrue(any("Страницы 9–12 не прочитаны" in w for w in result["warnings"]))
        self.assertTrue(any("Стр. 9–12 · обработка части не завершена" in w for w in result["warnings"]))

        # Callback from reread can cancel even once physical progress is at 100%.
        single = part(1, 1, 1, incomplete=[1], warnings=["Стр. 1 · текст не распознан"])
        with patch.object(ex, "parse_worker", return_value=single) as worker:
            callback = unittest.mock.Mock(side_effect=[None, RuntimeError("cancelled")])
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                ex.extract_pdf(b"synthetic", progress=callback)
        self.assertEqual(worker.call_count, 1)

    @unittest.skipUnless(shutil.which("tesseract") and (ex.DATA / "rus.traineddata").exists(), "Local OCR required")
    def test_real_scanned_pdf_retry_after_simulated_first_pass_timeout(self):
        # Real parser and Tesseract both passes; emulate a depleted initial
        # worker by suppressing only one page's extraction before parent merge.
        images = []
        font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 50)
        for n in range(1, 4):
            image = Image.new("RGB", (1100, 450), "white")
            draw = ImageDraw.Draw(image)
            draw.text((50, 50), f"Сертификат: ТЕСТ-{701+n}", font=font, fill="black")
            draw.text((50, 180), "Контроль участка", font=font, fill="black")
            images.append(image)
        out = io.BytesIO()
        images[0].save(out, "PDF", save_all=True, append_images=images[1:])
        raw = out.getvalue()
        digest = sha256(raw).digest()
        real_worker = ex.parse_worker
        calls = []

        def worker(ext, data, first, stop, **kwargs):
            calls.append((first, stop))
            parsed = real_worker(ext, data, first, stop, **kwargs)
            if (first, stop) == (1, ex.PDF_BATCH_PAGES):
                for key in ex.PDF_PAGE_KEYS:
                    parsed[key] = [entry for entry in parsed[key] if ex.pdf_row_page(key, entry) != 3]
                parsed["pdf_coverage"]["incomplete"] = [3]
                parsed["warnings"].append("Стр. 3 · OCR не завершено: проверьте оригинал")
            return parsed
        with patch.object(ex, "parse_worker", side_effect=worker):
            result = ex.extract("synthetic.pdf", raw)
        self.assertEqual(calls, [(1, ex.PDF_BATCH_PAGES), (3, 3)])
        self.assertEqual(result["pdf_coverage"], dict(total=3, first=1, completed=3, incomplete=[]))
        self.assertTrue(result["ocr"])
        self.assertEqual([ex.pdf_row_page("lines", l) for l in result["lines"]], [1, 1, 2, 2, 3, 3])
        for n in range(1, 4):
            lines = [l["text"] for l in result["lines"] if ex.pdf_row_page("lines", l) == n]
            self.assertTrue(any(str(701+n) in text for text in lines), lines)
        self.assertEqual(len(result["lines"]), len({l["ref"] for l in result["lines"]}))
        self.assertTrue(all(f["state"] == "pending" for f in result["facts"]))
        self.assertEqual(len([f for f in result["facts"] if f["key"] == "Сертификат"]), 3)
        self.assertNotIn("Стр. 3 · OCR не завершено: проверьте оригинал", result["warnings"])
        self.assertEqual(sha256(raw).digest(), digest)


if __name__ == "__main__":
    unittest.main()
