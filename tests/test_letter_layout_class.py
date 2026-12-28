"""Independent historical letter samples, exact own identity and safe class."""
import io
import json
import unittest
from hashlib import sha256
from zipfile import ZipFile

from docx import Document
from docx.shared import Inches
from docx.enum.table import WD_TABLE_ALIGNMENT

from server import forms, letter_sample
import test_letter_addressee as helpers
from test_letter_image_brand import graphic
from test_letter_sample import OLD_SIGNATURE, float_picture
from test_shared_library import session


def historical(marker,*,variant=False,company="Линия Света",different_merge=False):
    image=graphic(["ФИРМЕННАЯ ШАПКА" if variant else "МАРКА ОРГАНИЗАЦИИ",
                   "Общество с ограниченной ответственностью «"+company+"»",
                   "ООО «"+company+"»",
                   "Учебный филиал"])
    doc=Document();section=doc.sections[0]
    section.page_width=Inches(8.2677);section.page_height=Inches(11.6929)
    section.left_margin=Inches(1.18);section.right_margin=Inches(.59 if variant else .39)
    section.top_margin=Inches(.4);section.bottom_margin=Inches(.4)
    picture=doc.add_paragraph().add_run().add_picture(io.BytesIO(image),width=Inches(8.2 if variant else 6.9))
    float_picture(picture,x=100000,y=500000)
    doc.add_paragraph("")
    table=doc.add_table(rows=3,cols=6);table.alignment=WD_TABLE_ALIGNMENT.LEFT
    for row in range(2):
        table.cell(row,0).merge(table.cell(row,2)).text="СТАРЫЕ ДАННЫЕ "+marker
        table.cell(row,3).merge(table.cell(row,5)).text="СТАРЫЙ АДРЕСАТ "+marker
    if different_merge:
        table.cell(2,0).merge(table.cell(2,2)).text="СТАРЫЙ НОМЕР "+marker
        table.cell(2,3).merge(table.cell(2,5)).text="СТАРАЯ ДАТА "+marker
    else:
        table.cell(2,0).merge(table.cell(2,5)).text="СТАРЫЙ НОМЕР "+marker
    doc.add_paragraph("Кому: прежний адресат "+marker)
    doc.add_paragraph("Уважаемый прежний адресат!")
    doc.add_paragraph("Прежнее содержание письма не связано с новым распоряжением: "+marker)
    doc.add_paragraph().add_run().add_picture(io.BytesIO(OLD_SIGNATURE),width=Inches(1))
    doc.add_paragraph("С уважением, прежнее имя "+marker)
    for i in range(13 if variant else 9):
        doc.add_paragraph("")
    out=io.BytesIO();doc.save(out)
    return out.getvalue(),image


class LetterClass(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask
    assert_slot=helpers.LetterRecipient.assert_slot

    def ready(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")

    def test_dominant_exact_class_with_different_raster_and_cosmetic_geometry(self):
        self.ready()
        c=session();p=self.fresh_root(c)
        docs=[]
        images=[]
        for i in (1,2,3):
            raw,image=historical("СТАРЫЙ-"+str(i),variant=i==3)
            docs.append(self.put_root(c,p,f"Письмо {i}.docx",raw,"organization"))
            images.append(image)
        self.assertEqual(sha256(images[0]).hexdigest(),sha256(images[1]).hexdigest())
        self.assertNotEqual(sha256(images[0]).hexdigest(),sha256(images[2]).hexdigest())
        decoy,_=historical("ПРОЕКТНЫЙ",company="Чужая компания",different_merge=True)
        self.put_root(c,p,"Проектное письмо.docx",decoy,"project")
        self.put_root(c,p,"Договор.txt",(
            "Договор: К-47\nСубподрядчик: ООО «Линия Света»\nПодрядчик: ООО «Учебный Контур»"
        ).encode(),"project")
        d=self.ask(c,p,"Составь письмо на заказчика о допуске на площадку")
        self.assertEqual(d["activeTemplate"],docs[1]["id"],d["warnings"])
        proof=d["letterFormSelection"]
        self.assertEqual(proof["exactClassSize"],2)
        self.assertEqual(proof["selected"],docs[1]["id"])
        self.assertEqual({m["doc"] for m in proof["members"]},{x["id"] for x in docs})
        self.assertEqual(len({m["identity"]["imageProof"]["proof"]["originalImageDigest"] for m in proof["members"]}),2)
        self.assertTrue(all(m["identity"]["imageProof"]["proof"]["short"]=="ООО «Линия Света»" for m in proof["members"]))
        self.assertEqual(d["letterAddressee"]["provisional"]["value"],"ООО «Учебный Контур»")
        word=self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Учебный Контур» (Подрядчик по договору)")
        with ZipFile(io.BytesIO(word)) as z:
            media=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            self.assertEqual(len(media),1)
            self.assertEqual(sha256(media[0]).hexdigest(),sha256(letter_sample._clean_logo(images[1])).hexdigest())
            text=z.read("word/document.xml").decode()
            self.assertNotIn("СТАРЫЕ ДАННЫЕ",text);self.assertNotIn("СТАРЫЙ АДРЕСАТ",text)
            self.assertNotIn("ПРОЕКТНЫЙ",text);self.assertNotIn("прежнее имя",text)
        self.assertEqual(len(Document(io.BytesIO(word)).tables[0].rows),3)
        self.assertEqual(len(Document(io.BytesIO(word)).tables[0].columns),6)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["letterFormSelection"],proof)
            self.assertFalse(any(n.startswith("sources/") for n in z.namelist()))
        # Revoking a non-selected exemplar invalidates the class proof,
        # rather than serving the former automatic choice silently.
        third=c.get(p+"/docs/"+docs[2]["id"]).json()
        c.post(p+"/docs/"+third["id"]+"/review",json={"status":"rejected","version":third["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)
        fresh=self.ask(c,p,"Составь письмо заказчику о другой теме")
        self.assertEqual(fresh["activeTemplate"],docs[1]["id"])
        self.assertFalse(fresh["letterFormSelection"])

    def test_tie_compatible_different_banners_chooses_latest_upload(self):
        self.ready()
        c=session();p=self.fresh_root(c)
        raw,_=historical("ПРЕЖНЕЕ")
        self.put_root(c,p,"Письмо первое.docx",raw,"organization")
        raw,_=historical("ДРУГОЕ",variant=True)
        latest=self.put_root(c,p,"Письмо второе.docx",raw,"organization")
        d=self.ask(c,p,"Составь письмо о проверке доступа")
        self.assertEqual(d["activeTemplate"],latest["id"])
        self.assertEqual(d["letterFormSelection"]["exactClassSize"],1)
        word=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertIn("о проверке доступа"," ".join(forms.content(x) for x in helpers.contents(word)))

    def test_conflicting_company_or_incompatible_merge_still_clarifies(self):
        self.ready()
        for company,merge in [("Другая компания",False),("Линия Света",True)]:
            c=session();p=self.fresh_root(c)
            raw,_=historical("А")
            self.put_root(c,p,"Письмо первое.docx",raw,"organization")
            raw,_=historical("Б",variant=True,company=company,different_merge=merge)
            self.put_root(c,p,"Письмо второе.docx",raw,"organization")
            r=c.post(p+"/command",json={"query":"Составь письмо заказчику о доступе","automatic":True}).raise_for_status().json()
            self.assertEqual(r["result"]["kind"],"clarify",r["result"])
            self.assertFalse(r["project"]["drafts"])

    def test_share_one_approved_original_does_not_expose_other_class_members(self):
        self.ready()
        from test_shared_library import project,upload,promote,grant
        c=session()
        org=c.post("/api/organizations",json={"name":"Фиктивный Маяк"}).raise_for_status().json()["id"]
        source=project(c,"Источник образцов",org)
        target=project(c,"Получатель одного бланка",org)
        raws={}
        for i in (1,2):
            raw,_=historical("НЕ ПЕРЕНОСИТЬ "+str(i),company="Фиктивный Маяк",variant=i==2)
            doc=upload(c,source,f"Письмо {i}.docx",raw,"organization","company","letter_form")
            raws[doc["id"]]=raw
        d=self.ask(c,source,"Составь письмо о новом допуске")
        self.assertEqual(len(d["letterFormSelection"]["members"]),2)
        selected=c.get(source+"/docs/"+d["activeTemplate"]).raise_for_status().json()
        self.assertTrue(selected["letterDerived"]["classSelection"])
        rev=promote(c,source,selected,"organization","company").raise_for_status().json()
        copied=grant(c,target,rev["id"],"company").raise_for_status().json()["granted"]
        shared=c.get(target+"/docs/"+copied).raise_for_status().json()
        self.assertNotIn("letterDerived",shared)
        self.assertEqual(c.get(target+"/docs/"+copied+"/file").content,raws[selected["id"]])
