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

    def test_product_size_pair_and_contiguous_standalone_scan(self):
        doc=cert("a","M-6420")
        doc["lines"]=[dict(ref="Скан · 1",text="Сертификат качества № M-6420"),
                      dict(ref="Скан · 2",text="Труба сварная"),
                      dict(ref="Скан · 3",text="Ø168х6,00 ГОСТ 1111")]
        wrong=cert("b","M-9981","Труба сварная 168х60 мм")
        split=cert("c","M-9992","Труба диаметром 168 мм; толщина 6 мм")
        kind,answer,refs=lookup(graph([doc,wrong,split],"Какой номер сертификата качества на трубу 168х6?"))
        self.assertEqual(kind,"answer");self.assertIn("M-6420",answer)
        self.assertEqual({r["ref"] for r in refs},{"Скан · 1","Скан · 2","Скан · 3"})
        self.assertTrue(all(r["provisional"] for r in refs))
        self.assertNotIn("M-9981",answer);self.assertNotIn("M-9992",answer)
        # Disjoint source lines must not be silently joined.
        doc["lines"][2]["ref"]="Скан · 5"
        kind,answer,_=lookup(graph([doc],"Какой номер сертификата качества на трубу 168х6?"))
        self.assertEqual(kind,"clarify");self.assertNotIn("M-6420",answer)

    def test_size_in_filename_only_is_not_a_material_fact(self):
        doc=cert("a","P-2744","Труба 89х4,5 мм");doc["name"]="Труба 89х4.jpg"
        kind,answer,refs=lookup(graph([doc],"Какой номер сертификата качества на трубу 89х4?"))
        self.assertEqual(kind,"clarify");self.assertIn("P-2744",answer)
        self.assertIn("не подтверждено",answer)
        self.assertTrue(all(r["provisional"] for r in refs))

    def test_scan_header_split_and_common_product_inflection(self):
        doc=cert("a","X-6671")
        doc["lines"]=[dict(ref="Скан · 1",text="СЕРТИФИКАТ СООТВЕТСТВИЯ"),
                      dict(ref="Скан · 2",text="№ X-6671"),
                      dict(ref="Скан · 8",text="Элементы колодцев канализационных")]
        kind,answer,refs=lookup(graph([doc],"Какой номер сертификата на колодцы?"))
        self.assertEqual(kind,"answer");self.assertIn("X-6671",answer)
        self.assertEqual({r["ref"] for r in refs},{"Скан · 1","Скан · 2","Скан · 8"})

    def test_three_scan_rows_only_if_product_description_continues(self):
        doc=cert("a","F-8841")
        doc["lines"]=[dict(ref="Скан · 1",text="Сертификат качества № F-8841"),
                      dict(ref="Скан · 7",text="Труба сварная"),
                      dict(ref="Скан · 8",text="стальная прямошовная ст10"),
                      dict(ref="Скан · 9",text="Ø114х5,0 ГОСТ 1111")]
        kind,answer,refs=lookup(graph([doc],"Какой номер сертификата качества на трубу 114х5?"))
        self.assertEqual(kind,"answer");self.assertIn("F-8841",answer)
        self.assertEqual(len(refs),4)
        doc["lines"][2]["text"]="Другой материал"
        self.assertEqual(lookup(graph([doc],"Какой номер сертификата качества на трубу 114х5?"))[0],"clarify")

    def test_registration_number_below_exact_conformity_title(self):
        doc=cert("a","not used")
        doc["lines"]=[dict(ref="Скан · 3",text="СЕРТИФИКАТ СООТВЕТСТВИЯ"),
                      dict(ref="Скан · 4",text="Регистрационный номер РОСС ZZ.001.P1234.002"),
                      dict(ref="Скан · 6",text="ОРГАН ПО СЕРТИФИКАЦИИ № ZZ.5555"),
                      dict(ref="Скан · 8",text="Элементы колодцев канализационных")]
        kind,answer,refs=lookup(graph([doc],"Какой номер сертификата на колодцы?"))
        self.assertEqual(kind,"answer");self.assertIn("РОСС ZZ.001.P1234.002",answer);self.assertNotIn("ZZ.5555",answer)
        self.assertTrue(all(r["provisional"] for r in refs))
        doc["uncertain"]=["Скан · 4"]
        kind,answer,_=lookup(graph([doc],"Какой номер сертификата на колодцы?"))
        self.assertEqual(kind,"clarify");self.assertIn("ненадёжно",answer)
        doc["lines"][1]["ref"]="Скан · 5"
        self.assertEqual(lookup(graph([doc],"Какой номер сертификата на колодцы?"))[0],"clarify")

    def test_other_query_not_intercepted(self):
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Какой сертификат качества требуется на материал?")))
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Сколько арматуры смонтировано?")))
        self.assertIsNone(lookup(graph([cert("a","C-2361")],"Покажи сертификат качества для арматуры 20 мм")))
