import io
import json
import unittest
from zipfile import ZipFile
from hashlib import sha256

from docx import Document
from docx.shared import Inches, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image
from test_shared_library import project, session, snapshot


def pic(color):
    b=io.BytesIO()
    Image.new("RGB",(100,30), color).save(b,format="PNG")
    return b.getvalue()


LOGO=pic("blue")
OLD_SIGNATURE=pic("red")


def float_picture(shape, x=0, y=0):
    inline=shape._inline
    inline.tag=qn("wp:anchor")
    for key,value in {
        "distT":"0","distB":"0","distL":"0","distR":"0","simplePos":"0",
        "relativeHeight":"1","behindDoc":"0","locked":"0","layoutInCell":"1","allowOverlap":"1",
    }.items():
        inline.set(key,value)
    simple=OxmlElement("wp:simplePos")
    simple.set("x","0");simple.set("y","0")
    inline.insert(0,simple)
    for index,tag,relative,value in ((1,"wp:positionH","margin",x),(2,"wp:positionV","page",y)):
        pos=OxmlElement(tag);pos.set("relativeFrom",relative)
        offs=OxmlElement("wp:posOffset");offs.text=str(value);pos.append(offs)
        inline.insert(index,pos)
    wrap=OxmlElement("wp:wrapNone")
    docpr=inline.find(qn("wp:docPr"))
    docpr.addprevious(wrap)


def letter(name, marker, different=False, anchored=False, body_size=13):
    doc=Document()
    doc.sections[0].left_margin=Inches(1.2 if not different else 1.8)
    lead=doc.add_paragraph()
    logo=lead.add_run().add_picture(io.BytesIO(LOGO),width=Inches(2))
    if anchored:
        float_picture(logo,x=100000,y=500000)
        lead.add_run("Шапка организации")
    table=doc.add_table(rows=3, cols=2)
    table.cell(0,0).text="ООО «Фиктивный Маяк»"
    table.cell(0,1).text=f"СТАРЫЙ АДРЕСАТ {name}"
    table.cell(1,0).text=f"СТАРЫЕ РЕКВИЗИТЫ {marker}"
    table.cell(2,0).merge(table.cell(2,1)).text="Исх. № 12345"
    doc.add_paragraph(f"Кому: {name}")
    doc.add_paragraph(f"Тема: старый вопрос {marker}")
    doc.add_paragraph(f"Уважаемый {name}!")
    body=doc.add_paragraph(f"СТАРЫЙ ТЕКСТ {marker}: это прежняя переписка, не относящаяся к новому поручению.")
    body.runs[0].font.size=Pt(body_size)
    doc.add_paragraph(f"Список прежних работ {marker}",style="List Bullet")
    sign_image=doc.add_paragraph().add_run().add_picture(io.BytesIO(OLD_SIGNATURE),width=Inches(1))
    if anchored:
        float_picture(sign_image,y=6500000)
    doc.add_paragraph(f"С уважением, {name}")
    doc.add_paragraph(f"СТАРАЯ ПОДПИСЬ {marker}")
    for _ in range(20):
        doc.add_paragraph()
    b=io.BytesIO();doc.save(b);return b.getvalue()


class SampleLetter(unittest.TestCase):
    def upload(self,c,p,name,raw,scope="organization",block="company"):
        r=c.post(p+"/upload",params={"scope":scope,"block":block},
                 files={"file":(name,raw)}).raise_for_status().json()
        return c.get(p+"/docs/"+r["uploaded"]).json()

    def test_same_layout_two_examples_rebuilt_without_old_content(self):
        c=session();p=project(c,"Стенд письма")
        originals={}
        for n,m in (("Иванов","КРАСНЫЙ"),("Петров","ЗЕЛЁНЫЙ")):
            raw=letter(n,m)
            d=self.upload(c,p,f"Письмо по договору-{n}.docx",raw)
            originals[d["id"]]=raw
        self.upload(c,p,"Проектный пример.docx",letter("Сидоров","ЧУЖОЙ",True),"project","site")
        q="Составь письмо в адрес заказчика о новом въезде"
        r=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        d=r["project"]["drafts"][0]
        self.assertIn(d["activeTemplate"],originals)
        key=d["activeTemplate"]
        src=c.get(p+"/docs/"+key).json()
        self.assertEqual(src["status"],"review")
        self.assertIn("letterDerived",src)
        self.assertTrue(src["letterDerived"]["brandRetained"])
        self.assertEqual(c.get(p+"/docs/"+key+"/file").content,originals[key])
        msg="Просим согласовать новый въезд на площадку."
        result=c.post(p+"/orders",params={"key":d["id"],"version":r["project"]["version"]},
                     json={"type":"correspondence","query":q,"template":key,"templateRevision":src["revision"],
                           "partial":True,"correspondenceText":msg}).raise_for_status().json()
        d=result["project"]["drafts"][0]
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        url=p+"/orders/"+d["id"]
        raw=c.get(url+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(raw)) as z:
            xml="\n".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xml"))
            for old in ("СТАРЫЙ","СТАРЫЕ","СТАРАЯ","Иванов","Петров","КРАСНЫЙ","ЗЕЛЁНЫЙ","12345"):
                self.assertNotIn(old,xml)
            images=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            self.assertIn(LOGO,images)
            self.assertNotIn(OLD_SIGNATURE,images)
            self.assertIn(msg,xml)
            self.assertIn("ООО «Фиктивный Маяк»",xml)
        out=Document(io.BytesIO(raw))
        self.assertEqual((len(out.tables[0].rows),len(out.tables[0].columns)),(3,2))
        self.assertIs(out.tables[0].cell(2,0)._tc,out.tables[0].cell(2,1)._tc)
        self.assertEqual(out.sections[0].left_margin,Document(io.BytesIO(originals[key])).sections[0].left_margin)
        self.assertTrue(any(run.font.size==Pt(13) for para in out.paragraphs for run in para.runs if msg in run.text))
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertTrue(manifest["sources"][key]["derivedLayout"])
            self.assertFalse(manifest["sources"][key]["originalIncluded"])
            self.assertEqual(manifest["sources"][key]["sha256"],sha256(originals[key]).hexdigest())
            self.assertFalse(any(n.startswith("sources/") for n in z.namelist()))
        c.post(p+"/docs/"+key+"/review",json={"status":"rejected","version":src["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(url+"/word").status_code,409)

    def test_floating_logo_shared_stationery_despite_body_format_and_fragment(self):
        c=session();p=project(c,"Фирменная разметка")
        originals={}
        for n,m,size in (("Власов","СТАРОЕ-А",11),("Смирнов","СТАРОЕ-Б",15)):
            raw=letter(n,m,anchored=True,body_size=size)
            self.assertEqual(len(Document(io.BytesIO(raw)).inline_shapes),0)
            d=self.upload(c,p,f"Письмо-{n}.docx",raw)
            originals[d["id"]]=raw
        fragment=Document()
        fragment.add_paragraph("Уважаемый коллега!")
        fragment.add_paragraph("С уважением")
        buf=io.BytesIO();fragment.save(buf)
        self.upload(c,p,"Письмо-фрагмент.docx",buf.getvalue())
        q="Составь письмо заказчику о доступе"
        r=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        draft=r["project"]["drafts"][0]
        key=draft["activeTemplate"]
        self.assertIn(key,originals)
        src=c.get(p+"/docs/"+key).json()
        self.assertTrue(src["letterDerived"]["logoRetained"])
        result=c.post(p+"/orders",params={"key":draft["id"],"version":r["project"]["version"]},
                      json={"type":"correspondence","query":q,"template":key,"templateRevision":src["revision"],
                            "partial":True,"correspondenceText":"Просим открыть доступ."}).raise_for_status().json()
        draft=result["project"]["drafts"][0]
        self.assertEqual(draft["stage"],"verified",(draft["warnings"],draft.get("failure")))
        raw=c.get(p+"/orders/"+draft["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(raw)) as z:
            media=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            self.assertIn(LOGO,media)
            self.assertNotIn(OLD_SIGNATURE,media)
            self.assertEqual(len(media),1)
        self.assertEqual(len(Document(io.BytesIO(raw)).inline_shapes),1)

    def test_request_for_offer_is_not_commercial_proposal_template(self):
        c=session();p=project(c,"Учебная переписка")
        doc=Document(io.BytesIO(letter("Тестов","ПРЕЖНЕЕ")))
        # A subject and a substantive request for a quote must not classify
        # the completed letter as a reusable offer even with an offer filename.
        paragraphs=doc.paragraphs
        greeting=next(i for i,para in enumerate(paragraphs) if para.text.startswith("Уважаем"))
        paragraphs[greeting-1].text="О запросе коммерческого предложения"
        paragraphs[greeting+1].text="Просим предоставить коммерческое предложение на поставку учебных деталей."
        b=io.BytesIO();doc.save(b)
        rfq=self.upload(c,p,"О запросе коммерческого предложения.docx",b.getvalue())
        self.assertEqual(rfq["kind"],"other")
        from server.letter_sample import possible,safe_inspect
        self.assertTrue(possible(rfq))
        self.assertIsNotNone(safe_inspect(b.getvalue()))
        # A genuine native title remains available as a proposal form.
        d=Document();d.add_paragraph("Коммерческое предложение");d.add_paragraph("{{Текст предложения}}")
        b=io.BytesIO();d.save(b)
        true=self.upload(c,p,"Новый бланк.docx",b.getvalue())
        self.assertEqual(true["kind"],"offer_form")
        # A genuine offer asking for an answer to that offer is not asking
        # its addressee to create a commercial offer.
        d=Document();d.add_paragraph("Коммерческое предложение")
        d.add_paragraph("Уважаемый коллега!")
        d.add_paragraph("Просим предоставить ответ по коммерческому предложению.")
        b=io.BytesIO();d.save(b)
        proposal=self.upload(c,p,"Готовое предложение.docx",b.getvalue())
        self.assertEqual(proposal["kind"],"offer_form")
        d=Document();d.add_paragraph("Договор")
        d.add_paragraph("О запросе коммерческого предложения")
        d.add_paragraph("Просим предоставить коммерческое предложение.")
        b=io.BytesIO();d.save(b)
        agreement=self.upload(c,p,"Договор условный.docx",b.getvalue())
        self.assertEqual(agreement["kind"],"contract")

    def test_lossy_layout_sign_and_offer_kind_do_not_block_raw_letter(self):
        from server.letter_sample import SIGN, safe_inspect, possible
        c=session();p=project(c,"Проверка неполного представления")
        raw=letter("Котов","ПРЕЖНЕЕ")
        d=Document(io.BytesIO(raw))
        sign=next(para for para in d.paragraphs if SIGN.match(para.text))
        sign.text="С уважением"
        sign.add_run().add_break()
        sign.add_run("Котов")
        buf=io.BytesIO();d.save(buf);raw=buf.getvalue()
        doc=self.upload(c,p,"Коммерческое предложение-7.docx",raw)
        self.assertNotEqual(doc["kind"],"offer_form")
        self.assertTrue(possible(dict(doc,kind="offer_form")))  # legacy stored type
        self.assertFalse(any(SIGN.match(r["text"]) for r in doc["layout"] if r["ref"].startswith("Абзац")))
        self.assertIsNotNone(safe_inspect(raw))
        q="Составь письмо заказчику о новом въезде"
        r=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        draft=r["project"]["drafts"][0]
        self.assertEqual(draft["activeTemplate"],doc["id"])
        self.assertEqual(c.get(p+"/docs/"+doc["id"]).json()["status"],"review")
        result=c.post(p+"/orders",params={"key":draft["id"],"version":r["project"]["version"]},
                      json={"type":"correspondence","query":q,"template":doc["id"],"templateRevision":doc["revision"],
                            "partial":True,"correspondenceText":"Просим согласовать новый въезд."}).raise_for_status().json()
        draft=result["project"]["drafts"][0]
        self.assertEqual(draft["stage"],"verified",(draft["warnings"],draft.get("failure")))
        out=c.get(p+"/orders/"+draft["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(out)) as z:
            xml=z.read("word/document.xml").decode()
            self.assertIn("Просим согласовать новый въезд.",xml)
            self.assertNotIn("Котов",xml)
            self.assertNotIn("ПРЕЖНЕЕ",xml)

    def test_first_paragraph_anchor_positioned_low_is_not_logo(self):
        from server.letter_sample import derive
        source=Document(io.BytesIO(letter("Орлов","СТАРОЕ",anchored=True)))
        anchor=next(source.paragraphs[0]._p.iter(qn("wp:anchor")))
        anchor.find(qn("wp:positionV")).find(qn("wp:posOffset")).text="6500000"
        buf=io.BytesIO();source.save(buf)
        derived=derive(buf.getvalue(),preserve_logo=True,company_name="Фиктивный Маяк")
        self.assertIsNotNone(derived)
        self.assertFalse(derived["logoRetained"])
        with ZipFile(io.BytesIO(derived["raw"])) as z:
            self.assertFalse(any(n.startswith("word/media/") for n in z.namelist()))

    def test_differing_layouts_ask_no_sample(self):
        c=session();p=project(c,"Неоднозначная канцелярия")
        self.upload(c,p,"Письмо первое.docx",letter("А","ПЕРВОЕ"))
        self.upload(c,p,"Письмо второе.docx",letter("Б","ВТОРОЕ",True))
        r=c.post(p+"/command",json={"query":"Сделать письмо в адрес заказчика","automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"clarify",r["result"])
        self.assertFalse(r["project"]["drafts"])
        self.assertEqual({x["name"] for x in r["result"]["sources"]}, {"Письмо первое.docx","Письмо второе.docx"})
        picked=c.post(p+"/command",json={"query":"Сделать письмо по образцу Письмо второе.docx",
                      "automatic":True}).raise_for_status().json()
        self.assertEqual(picked["result"]["kind"],"draft",picked["result"])
        selected=picked["project"]["drafts"][0]["activeTemplate"]
        src=c.get(p+"/docs/"+selected).raise_for_status().json()
        self.assertEqual(src["name"],"Письмо второе.docx")
        self.assertTrue(src["letterDerived"]["explicit"])
        self.assertFalse(src["letterDerived"]["logoRetained"])
