"""Synthetic acceptance: specific source requests with exact technical dimensions."""
import unittest
from unittest.mock import patch

from server import knowledge, provisional, source_lookup
from test_provisional_precision import document, graph
from test_shared_library import project, session


class SourceLookup(unittest.TestCase):
    def setUp(self):
        self.certificate = document(
            [("Скан · 1", "Удостверние качества 54321"),
             ("Скан · 8", "ф168х6,0, испытания удовлетворительно")],
            key="certificate", kind="certificate")
        self.wrong = document(
            [("Скан · 1", "Удостоверение качества 543210"),
             ("Скан · 8", "ф168х60,0, испытания удовлетворительно")],
            key="wrong", kind="certificate")
        self.drawings = [
            document([("Стр. 1 · 1", "Сертификат качества трубы 168х6, рабочий чертёж")],
                     key="drawing"+str(n), kind="design")
            for n in range(12)
        ]

    def test_explicit_certificate_beats_many_drawings_and_wrong_size_even_with_hostile_vectors(self):
        for query in ("Сертификат качества трубы 168х6",
                      "Найди сертификат качества трубы 168x6.00",
                      "Покажи паспорт качества трубы 168 × 6",
                      "Найди удостоверение качества на трубу диаметром 168 мм"):
            with self.subTest(query=query):
                with patch.object(knowledge,"semantic_enabled",return_value=True), patch.object(
                    knowledge,"neural_scores",side_effect=lambda p,q,rows:[0.99]*len(rows)):
                    hits=provisional.retrieve(graph(query,self.wrong,*self.drawings,self.certificate))
                if "диаметром" in query:
                    # Both wall thicknesses satisfy a diameter-only question,
                    # but no drawing and no different diameter may appear.
                    self.assertEqual({h["doc"] for h in hits},{"certificate","wrong"},hits)
                else:
                    self.assertEqual({h["doc"] for h in hits},{"certificate"},hits)
                    self.assertEqual(hits[0]["text"],self.certificate["lines"][1]["text"])
                self.assertTrue(all(h["provisional"] and "не проверено" in h["warning"] for h in hits))

    def test_exact_certificate_number_still_works(self):
        with patch.object(knowledge,"semantic_enabled",return_value=False):
            hits=provisional.retrieve(graph("Сертификат №54321",self.wrong,*self.drawings,self.certificate))
        self.assertEqual([h["doc"] for h in hits],["certificate"],hits)
        self.assertEqual(hits[0]["ref"],"Скан · 1")

    def test_wrong_size_or_filename_is_not_evidence(self):
        filename=document([("Скан · 1","Удостверние качества 47211")],
                          key="filename",name="Сертификат трубы 168х6.jpg",kind="certificate")
        with patch.object(knowledge,"semantic_enabled",return_value=True), patch.object(
            knowledge,"neural_scores",side_effect=lambda p,q,rows:[0.98]*len(rows)):
            hits=provisional.retrieve(graph("Найди сертификат качества трубы 168х6",filename,self.wrong,*self.drawings))
        self.assertEqual(hits,[])

    def test_exact_dimension_does_not_match_embedded_or_other_ids(self):
        lookup=source_lookup.parse("Найди сертификат трубы 168х6")
        for text in ("ф168х6,1","ф168х60","ф1680х6","A168х6","K-168х6","168х6х10","№168х6","модель 168х6","ф0168х6"):
            with self.subTest(text=text):
                self.assertFalse(lookup.contains_identifiers(text))
        for text in ("ф168х6,00","Ø168x6.0","⌀ 168 × 6","Труба 168х6","ф168х6мм"):
            with self.subTest(text=text):
                self.assertTrue(lookup.contains_identifiers(text))
        for query in ("Найди сертификат №168х6","Найди сертификат трубы Т-168х6","Найди сертификат трубы артикул 168х6"):
            with self.subTest(query=query):
                other=source_lookup.parse(query)
                self.assertFalse(other.dimensions)
                self.assertFalse(other.contains_identifiers("ф168х6,0"))

    def test_single_image_header_is_separate_and_never_an_inferred_number(self):
        original=document([("Скан · 1","Удстврение качеств 54321"),
                           ("Скан · 8","ф168х6,0")],
                          key="single",kind="certificate",name="Скан качества.jpg")
        other=document([("Скан · 1","Удстврение качеств 99881"),
                        ("Скан · 8","ф168х6,0")],
                       key="second",kind="certificate",name="Другой скан.png")
        query="Найди сертификат качества трубы 168х6 и его номер"
        with patch.object(knowledge,"semantic_enabled",return_value=False):
            hits=provisional.retrieve(graph(query,original,self.wrong,*self.drawings))
            self.assertEqual([(h["doc"],h["ref"]) for h in hits],[("single","Скан · 8"),("single","Скан · 1")])
            self.assertEqual(hits[1]["text"],"Удстврение качеств 54321")
            self.assertTrue(hits[1]["imageHeaderContext"] and hits[1]["provisional"])
            self.assertIn("номер сертификата не установлен автоматически",hits[1]["warning"])
            ambiguous=provisional.retrieve(graph(query,original,other))
            self.assertFalse(any(h.get("imageHeaderContext") for h in ambiguous))
            plain=provisional.retrieve(graph("Найди сертификат качества трубы 168х6",original))
            self.assertFalse(any(h.get("imageHeaderContext") for h in plain))
            pdf=provisional.retrieve(graph(query,{**original,"name":"Многостраничный сертификат.pdf"}))
            self.assertFalse(any(h.get("imageHeaderContext") for h in pdf))

    def test_diameter_only_is_not_a_serial_number(self):
        lookup=source_lookup.parse("Найди сертификат трубы диаметром 168 мм")
        for text in ("№ ф168","модель ф168х6","ф1680","Диаметр 168,1 мм"):
            self.assertFalse(lookup.contains_identifiers(text),text)
        for text in ("ф168","Диаметр 168,00 мм","Труба 168х6"):
            self.assertTrue(lookup.contains_identifiers(text),text)

    def test_other_explicit_source_types_use_same_routing(self):
        protocol=document([("Стр. 1 · 1","Проверка 7028")],key="protocol",kind="protocol")
        drawing=document([("Стр. 1 · 1","Протокол испытаний 7028")],key="drawing",kind="design")
        with patch.object(knowledge,"semantic_enabled",return_value=False):
            hits=provisional.retrieve(graph("Найди протокол испытаний №7028",drawing,protocol))
        self.assertEqual([h["doc"] for h in hits],["protocol"],hits)
        self.assertEqual(hits[0]["text"],"Проверка 7028")

    def test_generic_work_query_or_multi_source_request_unmodified(self):
        for query in ("Покажи сведения о трубе 168х6",
                      "Какие сертификаты предусмотрены проектом для трубы 168х6?",
                      "Сравни сертификат и чертёж трубы 168х6",
                      "Найди сертификат и чертёж трубы 168х6"):
            result=source_lookup.parse(query)
            self.assertFalse(result.kinds,query)
            self.assertFalse(result.dimensions,query)
            self.assertEqual(result.query,query)
        with patch.object(knowledge,"semantic_enabled",return_value=False):
            hits=provisional.retrieve(graph("Труба 168х6",self.wrong,*self.drawings,self.certificate))
        self.assertTrue(any(h["doc"].startswith("drawing") for h in hits),hits)


class SourceLookupHttp(unittest.TestCase):
    def test_search_and_command_from_real_endpoints_with_confirmed_drawing_and_pending_certificate(self):
        c=session()
        p=project(c,"Синтетическая приёмка документов")
        def upload(name,text):
            r=c.post(p+"/upload",params={"scope":"project","block":"site"},
                     files={"file":(name,text.encode())}).raise_for_status().json()
            return c.get(p+"/docs/"+r["uploaded"]).raise_for_status().json()
        with patch.object(knowledge,"semantic_enabled",return_value=False):
            # Text fixtures are invented; names route type, never supply the dimension.
            cert=upload("Сертификат качества.txt",
                        "Удостверние качества 65432\n"+("Показатели механических испытаний. "*6)+"\nф108х4,0")
            wrong=upload("Сертификат иной толщины.txt","Номер 81124\nф108х40,0")
            drawing=upload("Чертёж проекта.txt","Рабочая документация\nСертификат качества трубы 108х4")
            self.assertEqual(cert["kind"],"certificate")
            self.assertEqual(wrong["kind"],"certificate")
            self.assertEqual(drawing["kind"],"design")
            c.post(p+"/docs/"+drawing["id"]+"/review",json={
                "status":"confirmed","kind":"design","scope":"project","version":drawing["revision"],
                "facts":[dict(key=f["key"],ref=f["ref"],value=f["value"],state="confirmed") for f in drawing["facts"]],
            }).raise_for_status()
            q="Найди сертификат качества трубы 108х4"
            hits=c.get(p+"/search",params={"q":q}).raise_for_status().json()
            self.assertEqual([h["doc"] for h in hits],[cert["id"]],hits)
            self.assertEqual(hits[0]["text"],"ф108х4,0")
            result=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()["result"]
            self.assertEqual(result["kind"],"clarify",result)
            self.assertEqual({h["doc"] for h in result["sources"]},{cert["id"]},result)
            self.assertIn("не проверено",result["answer"])
            after=c.get(p+"/docs/"+cert["id"]).raise_for_status().json()
            self.assertEqual(after["status"],"review")
            self.assertEqual(after["facts"],cert["facts"])
            self.assertEqual(after["revision"],cert["revision"])
            # Confirming the real source must not reintroduce the drawing or the
            # wrong wall thickness. The confirmed projection is also searched.
            c.post(p+"/docs/"+cert["id"]+"/review",json={
                "status":"confirmed","kind":"certificate","scope":"project","version":cert["revision"],
                "facts":[dict(key=f["key"],ref=f["ref"],value=f["value"],state="confirmed") for f in cert["facts"]],
            }).raise_for_status()
            confirmed_hits=c.get(p+"/search",params={"q":q}).raise_for_status().json()
            self.assertEqual({h["doc"] for h in confirmed_hits},{cert["id"]},confirmed_hits)
            self.assertEqual(confirmed_hits[0]["text"],"ф108х4,0")
            self.assertFalse(confirmed_hits[0].get("provisional",False))
            result=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()["result"]
            self.assertEqual({h["doc"] for h in result["sources"]},{cert["id"]},result)
