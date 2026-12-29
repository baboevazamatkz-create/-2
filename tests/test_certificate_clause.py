import unittest
from server.certificate_clause import lookup
from server.evidence import Evidence


def cert(id,number,material="Прокат арматурный диаметром 20 мм",scope="project",status="review"):
    return dict(id=id,name="scan-9999.pdf",scope=scope,kind="certificate",status=status,
        version=1,revision="r-"+id,digest="fake",blocks=["site"],ocr=True,uncertain=[],warnings=[],
        pdf_coverage=dict(total=1,completed=1,incomplete=[]),facts=[],
        lines=[dict(ref="Стр. 1 · 1",text="Сертификат качества № "+number),
               dict(ref="Стр. 1 · 2",text=material)])


def graph(docs,q):
    return Evidence(dict(id="synthetic",blocks=[dict(id="root",type="project",name="Объект"),
                        dict(id="site",type="object",name="Участок")],links=[],docs=docs),q)


class CertificateNumber(unittest.TestCase):
    def test_exact_literal_not_filename_or_other_diameter(self):
        g=graph([cert("a","C-2361"),cert("b","C-8839","Прокат арматурный диаметром 12 мм")],
                "Какой номер сертификата качества для арматуры 20 мм?")
        kind,answer,refs=lookup(g)
        self.assertEqual(kind,"answer")
        self.assertIn("C-2361",answer)
        self.assertNotIn("9999",answer)
        self.assertNotIn("C-8839",answer)
        self.assertTrue(all(r["sourceStatus"]=="review" and r["provisional"] for r in refs))
        self.assertEqual({r["ref"] for r in refs},{"Стр. 1 · 1","Стр. 1 · 2"})

    def test_wrong_dimension_and_ambiguous_certificate_never_guessed(self):
        kind,answer,_=lookup(graph([cert("a","C-2361","Номер партии 20; прокат арматурный диаметром 12 мм")],
                "Номер сертификата качества для арматуры 20 мм?"))
        self.assertEqual(kind,"clarify")
        self.assertNotIn("C-2361",answer)
        kind,answer,_=lookup(graph([cert("a","C-2361"),cert("b","C-8839")],
                "Номер сертификата качества для арматуры 20 мм?"))
        self.assertEqual(kind,"clarify")
        self.assertNotIn("C-2361",answer)

    def test_filename_only_suggests_document_but_never_supplies_number_or_material(self):
        d=cert("a","C-2361","Сталь горячекатаная")
        d["name"]="Сертификат 9999 арматура 20 мм.pdf"
        kind,answer,refs=lookup(graph([d],"Какой номер сертификата качества для арматуры 20 мм?"))
        self.assertEqual(kind,"clarify")
        self.assertIn("C-2361",answer)
        self.assertNotIn("9999",answer)
        self.assertIn("не подтверждено",answer)
        self.assertTrue(all(r["provisional"] for r in refs))

    def test_pending_native_certificate_api_uses_exact_original_number(self):
        from test_shared_library import project, session, upload
        c=session();p=project(c,"Другой стенд")
        from docx import Document
        from io import BytesIO
        native=Document();native.add_heading("Сертификат качества № MK-4817",0)
        native.add_paragraph("Прокат круглый диаметром 24 мм")
        raw=BytesIO();native.save(raw)
        doc=upload(c,p,"Сертификат 0000.docx",raw.getvalue(),"project","site","certificate",confirm=False)
        result=c.post(p+"/command",json={"query":"Какой номер сертификата качества для круглого проката 24 мм?"}).raise_for_status().json()["result"]
        self.assertEqual(result["kind"],"answer")
        self.assertIn("MK-4817",result["answer"])
        self.assertNotIn("0000",result["answer"].splitlines()[0])
        self.assertTrue(result["sources"])
        self.assertTrue(all(r["sourceStatus"]=="review" for r in result["sources"]))
        self.assertEqual(c.get(p+"/docs/"+doc["id"]).json()["status"],"review")

    def test_normal_inflection_for_material_without_dimensions(self):
        d=cert("a","C-2361","Наименование продукции: сталь горячекатаная")
        kind,answer,refs=lookup(graph([d],"Какой номер сертификата качества для стали горячекатаной?"))
        self.assertEqual(kind,"answer")
        self.assertIn("C-2361",answer)
        self.assertTrue(refs)

    def test_other_query_not_intercepted(self):
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Какой сертификат качества требуется на материал?")))
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Сколько арматуры смонтировано?")))
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Покажи сертификат качества для арматуры 20 мм")))
