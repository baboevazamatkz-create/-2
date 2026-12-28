"""Independent role-safe AOSR draft holdouts; no real organization records."""
import io
import json
import unittest
from hashlib import sha256
from zipfile import ZipFile

from server import forms, mapped_participants, extraction, letter_addressee
from docx import Document
from test_primary_work_request import completed_captions, OLD
from test_shared_library import session, project, upload
import test_letter_addressee as helpers
from test_letter_image_brand import raster_letter
from test_contract_declared_aliases import LINES


TITLE="Акт освидетельствования скрытых работ"
QUERY="Составь АОСР на монтаж опор Ф-92"
OWN="ООО «Условная Линия»"
UPSTREAM="ООО «Условный Мост»"
ROLES=[
    "Подрядчик", "Субподрядчик", "Заказчик", "Проектировщик",
    "Представитель подрядчика", "Реквизиты подрядчика",
    "Лицо, осуществляющее строительство", "ФИО представителя субподрядчика",
    "Наименование скрытых работ",
]


class MappedParticipants(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask

    def setUp(self):
        self.c=session()
        self.p=self.fresh_root(self.c)

    def form(self, labels=ROLES, width=13):
        original=completed_captions(TITLE,labels,width=width)
        doc=Document(io.BytesIO(original))
        for i,label in enumerate(labels):
            if label in {"Заказчик","Проектировщик"}:
                doc.tables[0].cell(i*2,0).text="ООО «АРХИВНАЯ СТОРОНА»"
            elif "ФИО" in label or "Представитель" in label:
                doc.tables[0].cell(i*2,0).text="Иванов И.И. · СТАРАЯ ПОДПИСЬ"
        out=io.BytesIO();doc.save(out);self.raw=out.getvalue()
        self.specimen=self.put_root(self.c,self.p,"Форма скрытых работ.docx",self.raw,"knowledge")
        return self.specimen

    def card(self,role="Субподрядчик"):
        raw=f"{role}: {OWN}".encode()
        return self.put_root(self.c,self.p,"Карточка организации.txt",raw,"organization"),raw

    def contract(self,own_role="Субподрядчик",other_role="Подрядчик",name="Договор субподряда.txt"):
        raw=f"Договор: УК-91\n{own_role}: {OWN}\n{other_role}: {UPSTREAM}".encode()
        return self.put_root(self.c,self.p,name,raw,"project"),raw

    def draft(self):
        d=self.ask(self.c,self.p,QUERY)
        self.assertEqual(d["activeTemplate"],self.specimen["id"],d.get("warnings"))
        self.assertEqual(d["stage"],"verified",d.get("failure"))
        return d

    def assert_word(self,d):
        url=self.p+"/orders/"+d["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(word)) as z:
            root=forms.xml(z.read("word/document.xml"))
            ps=list(root.iter(forms.W+"p"))
            body=root.find(forms.W+"body")
            direct=[forms.content(p) for p in body if p.tag==forms.W+"p"]
            text="\n".join(forms.content(p) for p in ps)
        self.assertNotIn(OLD,text)
        self.assertNotIn("СТАРАЯ ПОДПИСЬ",text)
        self.assertNotIn("АРХИВНАЯ СТОРОНА",text)
        self.assertNotIn("Иванов И.И.",text)
        value=d.get("mappedParticipants",{})
        for key,item in value.get("slots",{}).items():
            hint=next(h for h in d["formFieldMap"] if h["field"]==key)
            self.assertEqual(item["formalRole"],hint["canonical"])
            self.assertEqual(hint["participantRoles"],[item["formalRole"]])
            self.assertEqual(forms.content(ps[hint["outputSlot"]["paragraph"]-1]),mapped_participants.display_value(item))
            self.assertIsNone(d["fields"][key])
        appendix=value.get("appendix",[])
        if appendix:
            start=direct.index(mapped_participants.APPENDIX_TITLE)
            self.assertEqual(direct[start+1:start+1+len(appendix)],appendix)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest.get("mappedParticipants"),value)
            self.assertEqual(z.read("draft.docx"),word)
            self.assertFalse(manifest["sources"][self.specimen["id"]]["originalIncluded"])
            if value:
                self.assertNotIn(value["own"]["doc"],manifest["sources"])
                self.assertNotIn(value["contract"]["doc"],manifest["sources"])
        self.assertEqual(self.c.get(self.p+"/docs/"+self.specimen["id"]+"/file").content,self.raw)
        return ps,text

    def test_native_root_card_and_contract_only_formal_roles(self):
        card,cardraw=self.card()
        contract,pdf=self.contract()
        self.form()
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual({x["formalRole"]:x["value"] for x in value["context"]},{"Подрядчик":UPSTREAM,"Субподрядчик":OWN})
        self.assertEqual(set(value["slots"]),{"Подрядчик","Субподрядчик"})
        self.assertEqual(value["own"]["doc"],card["id"])
        self.assertEqual(value["own"]["sourceDigest"],sha256(cardraw).hexdigest())
        self.assertEqual(value["contract"]["doc"],contract["id"])
        self.assertEqual(value["contract"]["sourceDigest"],sha256(pdf).hexdigest())
        ps,text=self.assert_word(d)
        self.assertEqual(text.count(UPSTREAM),1)
        self.assertEqual(text.count(OWN),1)
        for hint in d["formFieldMap"]:
            if hint["field"] not in value["slots"]:
                target=forms.content(ps[hint["outputSlot"]["paragraph"]-1])
                self.assertNotIn(UPSTREAM,target)
                self.assertNotIn(OWN,target)
        self.assertEqual(self.c.get(self.p+"/docs/"+contract["id"]+"/file").content,pdf)

    def test_ambiguous_physical_roles_and_narrow_cells_only_appendix(self):
        self.card()
        self.contract()
        self.form(["Заказчик","Подрядчик","Подрядчик",
                   "Представитель субподрядчика","Наименование скрытых работ"],width=4.5)
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual(value["slots"],{})
        self.assertEqual(len(value["appendix"]),2)
        self.assertTrue(all("НЕ ПРОВЕРЕНО" in x and "по договору" in x for x in value["appendix"]))
        ps,text=self.assert_word(d)
        for hint in d["formFieldMap"]:
            target=forms.content(ps[hint["outputSlot"]["paragraph"]-1])
            self.assertNotIn(UPSTREAM,target)
            self.assertNotIn(OWN,target)
        self.assertEqual(text.count(UPSTREAM),1)
        self.assertEqual(text.count(OWN),1)

    def test_no_own_proof_or_mismatched_role_never_suggests(self):
        self.contract()
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})
        self.card("Заказчик")
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})
        self.assert_word(d)

    def test_competing_contracts_or_own_cards_never_suggest(self):
        self.card()
        self.contract()
        self.contract(name="Договор второй.txt",other_role="Заказчик")
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    def test_ordinary_native_card_full_short_names_do_not_assume_role(self):
        doc=Document()
        doc.add_paragraph("Карточка организации")
        doc.add_paragraph("Полное наименование: Общество с ограниченной ответственностью «Условная Монтажная Компания»")
        doc.add_paragraph("Сокращённое наименование: "+OWN)
        doc.add_paragraph("Подписант: Старый директор")
        out=io.BytesIO();doc.save(out)
        card=self.put_root(self.c,self.p,"Карточка организации.docx",out.getvalue(),"organization")
        self.assertTrue(card.get("provisional_visibility",{}).get("lines"))
        self.contract()
        self.form()
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual(value["own"]["doc"],card["id"])
        self.assertEqual(value["own"]["role"],"")
        self.assertEqual(value["own"]["short"],OWN)
        self.assertEqual(value["own"]["full"],"Общество с ограниченной ответственностью «Условная Монтажная Компания»")
        self.assertEqual(len(value["own"]["proof"]["pairs"]),2)
        self.assertEqual(value["slots"]["Субподрядчик"]["value"],OWN)
        _,text=self.assert_word(d)
        self.assertNotIn("Старый директор",text)

    def test_incompatible_or_hidden_generic_card_names_do_not_supply_identity(self):
        doc=Document()
        doc.add_paragraph("Карточка организации")
        doc.add_paragraph("Полное наименование: Акционерное общество «Условная Линия»")
        p=doc.add_paragraph("Сокращённое наименование: "+OWN)
        p.runs[0].font.hidden=True
        out=io.BytesIO();doc.save(out)
        self.put_root(self.c,self.p,"Карточка организации.docx",out.getvalue(),"organization")
        self.contract()
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    def test_generic_card_aliases_overlap_two_contract_parties_no_identity(self):
        text=("Полное наименование: Общество с ограниченной ответственностью «Условный Мост»\n"
              "Сокращенное наименование: "+OWN).encode()
        self.put_root(self.c,self.p,"Карточка организации.txt",text,"organization")
        self.contract()
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    def test_visible_card_incompatible_legal_types_reject(self):
        text=("Полное наименование: Акционерное общество «Условная Линия»\n"
              "Сокращенное наименование: "+OWN).encode()
        self.put_root(self.c,self.p,"Карточка организации.txt",text,"organization")
        self.contract()
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    def test_supply_customer_or_subcontract_customer_stays_out_of_aosr_slot(self):
        self.card("Подрядчик")
        raw=f"Договор поставки оборудования\nДоговор: ПО-93\nПодрядчик: {OWN}\nЗаказчик: {UPSTREAM}".encode()
        self.put_root(self.c,self.p,"Договор поставки.txt",raw,"project")
        self.form()
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual({p["formalRole"] for p in value["context"]},{"Подрядчик","Заказчик"})
        self.assertEqual(value["slots"],{})
        self.assertEqual(len(value["appendix"]),2)
        self.assert_word(d)

    def test_exact_full_and_short_spelling_only_when_declared(self):
        self.card()
        full="Общество с ограниченной ответственностью «Условный Мост»"
        raw=f"Договор: УК-94\nСубподрядчик: {OWN}\nПодрядчик: {full}".encode()
        self.put_root(self.c,self.p,"Договор субподряда.txt",raw,"project")
        self.form(["Полное наименование подрядчика","Сокращенное наименование субподрядчика","Наименование скрытых работ"])
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual(value["slots"]["Подрядчик"]["value"],full)
        self.assertEqual(value["slots"]["Подрядчик"]["spelling"],"full")
        self.assertEqual(value["slots"]["Субподрядчик"]["value"],OWN)
        self.assertEqual(value["slots"]["Субподрядчик"]["spelling"],"short")
        self.assert_word(d)

    def test_same_legal_entity_under_two_roles_is_not_a_pair(self):
        self.card()
        raw=f"Договор: УК-95\nСубподрядчик: {OWN}\nПодрядчик: Общество с ограниченной ответственностью «Условная Линия»".encode()
        self.put_root(self.c,self.p,"Договор субподряда.txt",raw,"project")
        self.form()
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    def test_other_site_contract_not_used_and_corrupted_original_never_reissued(self):
        r=self.c.post("/api/projects?own=company",json={"project":{"name":"Проект границ"},
            "blocks":[{"id":"north","type":"object","name":"Северный объект"},
                      {"id":"south","type":"object","name":"Южный объект"},
                      {"id":"rules","type":"knowledge","name":"Нормы"},
                      {"id":"company","type":"organization","kind":"Генподрядчик","name":"Фиктивный Маяк"}]}).raise_for_status().json()
        self.p="/api/p/"+r["project"]["id"]
        self.raw=completed_captions(TITLE,["Генподрядчик","Заказчик","Наименование скрытых работ"])
        self.specimen=upload(self.c,self.p,"Форма скрытых работ.docx",self.raw,"knowledge","rules","other",confirm=False)
        card=upload(self.c,self.p,"Карточка организации.txt","Генподрядчик: ООО «Фиктивный Маяк»".encode(),"organization","company","card",confirm=False)
        raw="Договор генерального подряда\nДоговор: ГП-95\nГенподрядчик: ООО «Фиктивный Маяк»\nЗаказчик: ООО «Южный Заказчик»".encode()
        contract=upload(self.c,self.p,"Договор генерального подряда.txt",raw,"project","south","contract",confirm=False)
        self.assertEqual(self.ask(self.c,self.p,QUERY+" по объекту Северный объект")["mappedParticipants"],{})
        # Same bytes moved into explicit selected site now qualify; no other
        # source or graph object is inferred from the organization card.
        self.c.post(self.p+"/docs/"+contract["id"]+"/blocks",json={"blocks":["north"]}).raise_for_status()
        d=self.ask(self.c,self.p,QUERY+" по объекту Северный объект")
        self.assertTrue(d["mappedParticipants"])
        original=self.c.get(self.p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertTrue(original)
        from server.storage import database
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=? AND doc=?",(b"corrupted synthetic bytes",self.p.rsplit("/",1)[-1],contract["id"]))
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/package").status_code,409)

    def test_confirmed_override_not_replaced(self):
        self.card()
        self.contract()
        self.form()
        d=self.draft()
        # Server resolver also checks already accepted fields. It is not a
        # candidate selection or automatic factual confirmation.
        from server.storage import database, project as stored_project
        from server.evidence import Evidence
        from server.table_sample import derived_layouts
        pid=self.p.rsplit("/",1)[-1]
        owner=sha256(self.c.headers["Authorization"].split()[1].encode()).hexdigest()
        with database() as con:
            p=stored_project(con,owner,pid)
            graph=Evidence(p,QUERY)
            template=derived_layouts(graph,d["activeTemplate"])[0]
            fields=dict(d["fields"],Подрядчик={"value":"Ранее подтверждённое значение"})
            result=mapped_participants.resolve(graph,template,fields,{})
        self.assertNotIn("Подрядчик",result["slots"])
        self.assertFalse(any(v["formalRole"]=="Подрядчик" for v in result["context"]))
        self.assertEqual(result["slots"]["Субподрядчик"]["value"],OWN)

    def test_source_replacement_and_download_fail_closed(self):
        card,raw=self.card()
        contract,_=self.contract()
        self.form()
        old=self.draft()
        self.assertTrue(old["mappedParticipants"])
        # Confirm a contradictory manual card role, thereby retiring old proof.
        self.c.post(self.p+"/docs/"+card["id"]+"/review",json={
            "kind":"card","scope":"organization","status":"confirmed","version":card["revision"],
            "facts":[{"key":"Заказчик","ref":f["ref"],"state":"confirmed","value":f["value"]} for f in card["facts"]]
        }).raise_for_status()
        response=self.c.get(self.p+"/orders/"+old["id"]+"/word")
        if response.status_code==200:
            # Reissue may rebuild a safe changed draft; old preliminary
            # parties must not be present after its independent proof changed.
            with ZipFile(io.BytesIO(response.content)) as z:
                text=" ".join(forms.content(p) for p in forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            self.assertNotIn(UPSTREAM,text)
        else:
            self.assertEqual(response.status_code,409)
        d=self.draft()
        self.assertEqual(d["mappedParticipants"],{})

    @unittest.skipUnless(helpers.extraction_ready(),"Actual Russian OCR required")
    def test_real_raster_stationery_and_alias_contract_first_request_aosr(self):
        raw,logo,decoy=raster_letter("Южная Линия")
        own=self.put_root(self.c,self.p,"Прежнее письмо.docx",raw,"organization")
        pdf=helpers.scan_pdf([line.replace("Линия Света","Южная Линия") for line in LINES])
        contract=self.put_root(self.c,self.p,"Договор субподряда.pdf",pdf,"project")
        self.assertEqual(letter_addressee.pdf_preamble_gate(contract)[1],"ok")
        self.form(width=13)
        d=self.draft()
        value=d["mappedParticipants"]
        self.assertEqual(value["own"]["method"],"raster-stationery")
        self.assertEqual(value["own"]["doc"],own["id"])
        self.assertEqual(value["own"]["proof"]["proof"]["originalImageDigest"],sha256(logo).hexdigest())
        self.assertEqual(value["contract"]["doc"],contract["id"])
        self.assertEqual(value["contract"]["method"],"pdf-first-raster")
        self.assertEqual({x["formalRole"] for x in value["context"]},{"Субподрядчик","Подрядчик"})
        self.assertEqual(value["own"]["short"],"ООО «Южная Линия»")
        self.assertEqual(value["slots"]["Субподрядчик"]["value"],"ООО «Южная Линия»")
        expected="Общество с ограниченной ответственностью «Проектная Компания Северный Вектор» (ООО «Вектор»)"
        self.assertTrue(any(v["value"]==expected and v["formalRole"]=="Подрядчик" for v in value["context"]))
        self.assertNotIn("Заказчик",value["slots"])
        ps,text=self.assert_word(d)
        self.assertNotIn("Старый адресат",text)
        self.assertEqual(self.c.get(self.p+"/docs/"+own["id"]+"/file").content,raw)
        self.assertEqual(self.c.get(self.p+"/docs/"+contract["id"]+"/file").content,pdf)


if __name__=="__main__":
    unittest.main()
