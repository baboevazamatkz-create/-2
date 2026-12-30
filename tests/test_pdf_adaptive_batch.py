import subprocess
import unittest
from unittest.mock import patch
from server import extraction


class PDFAdaptiveBatch(unittest.TestCase):
    def test_first_multpage_timeout_is_retried_at_smaller_physical_ranges(self):
        calls=[]
        total=4
        def fake(ext,data,first,stop,timeout=60):
            calls.append((first,stop))
            if stop-first+1>1:
                try: raise subprocess.TimeoutExpired("worker",60)
                except subprocess.TimeoutExpired as exc:raise ValueError("Обработка части заняла больше минуты.") from exc
            return dict(lines=[{"ref":f"Стр. {first} · 1","text":f"Page {first}"}],
                        layout=[],slots=[],facts=[],items=[],ocr=True,uncertain=[],warnings=[],
                        pdf_coverage=dict(total=total,first=first,completed=first,incomplete=[]))
        with patch.object(extraction,"PDF_BATCH_PAGES",4),patch.object(extraction,"parse_worker",side_effect=fake):
            result=extraction.extract_pdf(b"test")
        self.assertEqual(result["pdf_coverage"],dict(total=4,first=1,completed=4,incomplete=[]))
        self.assertEqual([r["ref"] for r in result["lines"]],[f"Стр. {i} · 1" for i in range(1,5)])
        self.assertEqual(calls[:3],[(1,4),(1,2),(1,1)])

    def test_invalid_original_not_retried_as_timeout(self):
        with patch.object(extraction,"parse_worker",side_effect=ValueError("Повреждён")) as worker:
            with self.assertRaisesRegex(ValueError,"Повреждён"):extraction.extract_pdf(b"invalid")
            self.assertEqual(worker.call_count,1)
