"""Avoid expensive work on impossible uploads; report used-source limitations."""
import io
import unittest
from unittest.mock import patch
from openpyxl import Workbook
from test_shared_library import session, project, upload

class IngestPreflight(unittest.TestCase):
    def test_nonexistent_block_rejected_before_worker(self):
        c = session()
        path = project(c, "Очередь")
        with patch("server.main.extract", side_effect=AssertionError("parser ran")) as worker:
            response = c.post(path+"/upload",params={"block":"missing"},files={"file":("source.txt",b"hello")})
        self.assertEqual(response.status_code,400,response.text)
        worker.assert_not_called()

    def test_used_xlsx_warnings_follow_confirmed_result(self):
        c = session()
        path = project(c,"Проверка предупреждений")
        wb = Workbook()
        ws = wb.active
        ws.append(["Работы","Монтаж тестового коллектора"])
        ws.append(["Поставщик","Тестовая организация"])
        ws.append(["Секрет","Не отображать"])
        ws.row_dimensions[3].hidden = True
        out=io.BytesIO();wb.save(out)
        d=upload(c,path,"Поставка.xlsx",out.getvalue(),"project","site","record",confirm=True)
        result=c.post(path+"/command",json={"query":"Какой поставщик для монтажа тестового коллектора?"}).raise_for_status().json()["result"]
        self.assertIn("Тестовая организация", result["answer"])
        self.assertIn("предупреждения чтения", result["answer"])
        self.assertTrue(any(s["doc"]==d["id"] for s in result["sources"]))
