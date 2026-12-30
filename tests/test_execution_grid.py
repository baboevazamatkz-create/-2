import io
import unittest

from openpyxl import Workbook

from server.execution_grid import scan, select, gate, _run


def workbook(second=False, duplicate=False, formula=False, blank=False):
    wsbook=Workbook()
    s=wsbook.active
    s.title="Ведомость"
    s.merge_cells("B8:B10"); s["B8"]="Единица измерения"
    s.merge_cells("D8:D10"); s["D8"]="Наименование работ"
    s.merge_cells("E8:E10"); s["E8"]="Количество по смете"
    s.merge_cells("F8:G8"); s["F8"]="Выполнено работ"
    s.merge_cells("F9:F9"); s["F9"]="Май 2025 года"
    s["F10"]="Количество"; s["G9"]="Май 2025 года" if second else "Июнь 2025 года"
    s["G10"]="Количество"
    s.merge_cells("H8:H9"); s["H8"]="Остаток работ"; s["H10"]="Количество"
    for row,name,unit in [(11,"Укладка каменного бордюра","10 м"),(12,"Выемка скального грунта","100 м3")]:
        s.cell(row,4,name); s.cell(row,2,unit); s.cell(row,5,1000)
        s.cell(row,6,2.5); s.cell(row,7,3); s.cell(row,8,300)
    if formula: s["F11"]="=2+1"
    if blank: s["F11"]=None
    if duplicate:
        s["D13"]=s["D11"].value; s["B13"]="10 м"; s["F13"]=1
    f=io.BytesIO(); wsbook.save(f)
    return f.getvalue()


def test_hierarchical_period_unit_and_no_planned_or_remaining():
    data=scan(workbook())
    assert not data["incomplete"]
    assert len(data["records"])==2
    q="Какой фактический объём укладки каменного бордюра за май 2025?"
    assert gate(q)
    kind,text,refs=select(q,data["records"])
    assert kind=="answer" and "25 м" in text and "1000" not in text and "300" not in text
    assert refs[0]["ref"]=="Ведомость · строка 11"


def test_duplicate_period_or_work_and_unknown_total_never_sum():
    q="Какой фактический объём укладки каменного бордюра за май 2025?"
    kind,text,_=select(q,scan(workbook(second=True))["records"])
    assert kind=="clarify" and "25 м" in text and "30 м" in text
    chosen=select(q+" колонка F",scan(workbook(second=True))["records"])
    assert chosen[0]=="answer" and "25 м" in chosen[1]
    assert select(q,scan(workbook(duplicate=True))["records"])[0]=="clarify"
    assert select("Какой фактический объём монтажных работ?",scan(workbook())["records"])[0]=="clarify"


def test_blank_or_formula_is_not_a_fact():
    q="Какой фактический объём укладки каменного бордюра за май 2025?"
    assert select(q,scan(workbook(formula=True))["records"])[0]=="clarify"
    assert select(q,scan(workbook(blank=True))["records"])[0]=="clarify"


def test_bounded_worker_matches_local():
    assert _run(workbook())==__import__("json").loads(__import__("json").dumps(scan(workbook())))
class ExecutionGridTests(unittest.TestCase):
    def test_hierarchical(self):
        test_hierarchical_period_unit_and_no_planned_or_remaining()

    def test_duplicates_and_mixed_units(self):
        test_duplicate_period_or_work_and_unknown_total_never_sum()

    def test_blank_or_formula(self):
        test_blank_or_formula_is_not_a_fact()

    def test_worker(self):
        test_bounded_worker_matches_local()
    def test_explicit_rate_code_checks_native_column_and_subject(self):
        import openpyxl
        b=openpyxl.load_workbook(io.BytesIO(workbook()))
        sheet=b.active
        sheet["C8"]="Номер единичной расценки"
        sheet["C11"]="ФЕР27-02-012-01"
        sheet["C12"]="ФЕР01-01-001-01"
        raw=io.BytesIO();b.save(raw)
        records=scan(raw.getvalue())["records"]
        q="Какой фактический объём укладки каменного бордюра по расценке ФЕР27-02-012-01 за май 2025?"
        self.assertIn("25 м",select(q,records)[1])
        self.assertEqual(select(q.replace("ФЕР27-02-012-01","ФЕР01-01-001-01"),records)[0],"clarify")

    def test_conversational_rate_code_period_before_pdf_mark(self):
        import openpyxl
        from unittest.mock import patch
        from test_shared_library import project, session, upload
        b=openpyxl.load_workbook(io.BytesIO(workbook()))
        b.active["C8"]="Номер единичной расценки"
        b.active["C11"]="ФЕР27-02-012-01"
        b.active["C12"]="ФЕР01-01-001-01"
        raw=io.BytesIO();b.save(raw)
        c=session();p=project(c,"Отдельная периодическая приёмка")
        upload(c,p,"journal-period.xlsx",raw.getvalue(),"project","site","record")
        q="Какой объм работ по ФЕР27-02-012-01 за май 2025?"
        with patch("server.technical_pages.select",side_effect=AssertionError("journal cannot route to PDF mark")):
            r=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()["result"]
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("25 м",r["answer"],r)
        self.assertEqual({s["name"] for s in r["sources"]},{"journal-period.xlsx"})
        from server.execution_grid import periodic_code
        self.assertFalse(periodic_code("Какой плановый объём работ по ФЕР27-02-012-01 за май 2025?"))
        self.assertFalse(periodic_code("Какая стоимость по ФЕР27-02-012-01 за май 2025?"))

    def test_duplicate_identical_period_value_is_not_summed(self):
        import openpyxl
        b=openpyxl.load_workbook(io.BytesIO(workbook(second=True)))
        b.active["G11"]=b.active["F11"].value
        raw=io.BytesIO();b.save(raw)
        records=scan(raw.getvalue())["records"]
        kind,answer,_=select("Какой фактический объём укладки каменного бордюра за май 2025?",records)
        self.assertEqual(kind,"answer")
        self.assertIn("25 м",answer)
        self.assertNotIn("50 м",answer)
        self.assertIn("не суммируется",answer)

    def test_http_original_proof_and_scope(self):
        from test_shared_library import project, session, upload
        from server.storage import database
        c=session()
        p=project(c,"Временная приёмка Север")
        upload(c,p,"journal-a.xlsx",workbook(),"project","site","record")
        other=project(c,"Отдельная приёмка Юг")
        upload(c,other,"journal-b.xlsx",workbook(second=True),"project","site","record")
        q="Какой фактический объём укладки каменного бордюра за май 2025?"
        rs=c.post(p+"/command",json={"query":q}).raise_for_status().json()["result"]
        self.assertEqual(rs["kind"],"answer",rs)
        self.assertIn("25 м",rs["answer"])
        self.assertTrue(all(x["provisional"] for x in rs["sources"]))
        self.assertEqual({x["name"] for x in rs["sources"]},{"journal-a.xlsx"})
        self.assertIn("Ведомость · строка 11",{x["ref"] for x in rs["sources"]})
        self.assertIn("Ведомость · строка 8",{x["ref"] for x in rs["sources"]})
        pid=p.rsplit("/",1)[-1]
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=?", (b"damaged",pid))
        rs=c.post(p+"/command",json={"query":q}).raise_for_status().json()["result"]
        self.assertEqual(rs["kind"],"clarify",rs)
        self.assertNotIn("25 м",rs["answer"])