"""Independent synthetic AOSR cover holdouts; real user file names never encoded."""
import io
import shutil
import sys
import unittest
from zipfile import ZipFile
from PIL import Image, ImageDraw, ImageFont
from server import forms, mapped_cover, mapped_plan
from server.extraction import DATA
from test_primary_work_request import completed_captions, OLD
from test_shared_library import session, project, upload

TITLE = "Акт освидетельствования скрытых работ"
CAPTION = "наименование проектной документации, почтовый или строительный адрес объекта капитального строительства"
DESIGNER = "Лицо, осуществляющее подготовку проектной документации"
QUERY = "Подготовь АОСР на монтаж облицовочных рам"

def pdf(lines):
    image=Image.new("RGB",(1800,1400),"white")
    draw=ImageDraw.Draw(image)
    font=ImageFont.truetype("arial.ttf" if sys.platform=="win32" else "DejaVuSans.ttf",43)
    for i,line in enumerate(lines):
        draw.text((80,80+i*90),line,fill="black",font=font)
    out=io.BytesIO()
    image.save(out,format="PDF",resolution=180)
    return out.getvalue()

@unittest.skipUnless(shutil.which("tesseract") and (DATA/"rus.traineddata").exists(),"Local OCR required")
class MappedCover(unittest.TestCase):
    def test_cover_title_and_issuer_in_physical_slots_only_marked(self):
        c=session()
        p=project(c,"Сапфир")
        form=completed_captions(TITLE,[CAPTION,DESIGNER,"Наименование скрытых работ","Дата начала работ","Фактический объём"])
        template=upload(c,p,"Форма акта.docx",form,"knowledge","rules","other",confirm=False)
        raw=pdf(["Общество с ограниченной ответственностью", "«Вектор Полюс»", "Рабочая документация", "Строительство станции Сапфир", "АС-702"])
        cover=upload(c,p,"Проектная документация.pdf",raw,"project","site","design",confirm=False)
        self.assertEqual(cover["kind"],"design")
        self.assertEqual(cover["status"],"review")
        response=c.post(p+"/command",json={"query":QUERY,"automatic":True}).raise_for_status().json()
        self.assertEqual(response["result"]["kind"],"draft",response["result"])
        draft=next(x for x in response["project"]["drafts"] if x["id"]==response["result"]["draft"])
        self.assertEqual(draft["stage"],"verified",draft.get("warnings"))
        self.assertEqual(draft["activeTemplate"],template["id"])
        plan=draft["mappedPlan"]
        items={v["key"]:v for v in plan["context"]}
        self.assertEqual(items["Объект"]["doc"],cover["id"])
        self.assertIn("Сапфир",items["Объект"]["value"])
        self.assertIn("Вектор",items["Проектировщик"]["value"])
        self.assertTrue(all(not draft["fields"][key] for key in plan["slots"]))
        word=c.get(p+"/orders/"+draft["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            visible="\n".join(forms.content(x) for x in ps)
            for k,v in plan["slots"].items():
                target=next(h for h in draft["formFieldMap"] if h["field"]==k)
                self.assertIn(v["value"],forms.content(ps[target["outputSlot"]["paragraph"]-1]))
            self.assertNotIn(OLD,visible)
            self.assertTrue(items["Объект"]["partialAddress"])
            self.assertNotIn("адрес не подтверждён",visible)
            self.assertNotIn("Дата начала работ: 202",visible)
        # A second plausible cover is a veto, not a ranked name guess.
        upload(c,p,"Рабочая документация вторая.pdf",pdf(["Рабочая документация","Строительство станции Сапфир","АС-801"]),"project","site","design")
        response=c.post(p+"/command",json={"query":QUERY,"automatic":True}).raise_for_status().json()
        draft=next(x for x in response["project"]["drafts"] if x["id"]==response["result"]["draft"])
        self.assertNotIn("Объект",{v["key"] for v in draft["mappedPlan"]["context"]})

class CoverPlacement(unittest.TestCase):
    def test_explicit_rd_code_only(self):
        item={"key":"Обозначение РД","value":"АС-707","sourceType":"cover"}
        hint={"label":"Шифр рабочей документации","placement":"right","outputSlot":{"id":"a"}}
        self.assertTrue(mapped_cover.allowed_hint(hint,item))
        self.assertFalse(mapped_cover.allowed_hint(dict(hint,label="Исполнительный чертёж"),item))
        self.assertFalse(mapped_cover.allowed_hint(dict(hint,sourceRole="actual"),item))

    def test_marked_expandable_and_fixed_row(self):
        item={"key":"Объект","partialAddress":True,"value":"Строительство учебного объекта","sourceType":"cover","basisType":"plan"}
        h={"label":CAPTION,"placement":"caption_above","outputSlot":{"id":"slot"}}
        self.assertTrue(mapped_cover.allowed_hint(h,item))
        self.assertFalse(mapped_cover.allowed_hint(dict(h,label="Адрес объекта"),item))
        self.assertTrue(mapped_cover.fits(h,mapped_plan.display_value(item),{"widthTwips":10000,"fontHalfPoints":22,"exactHeightTwips":None}))
        self.assertFalse(mapped_cover.fits(h,mapped_plan.display_value(item),{"widthTwips":10000,"fontHalfPoints":22,"exactHeightTwips":249}))
        self.assertFalse(mapped_cover.fits(h,mapped_plan.display_value(item),{"widthTwips":1500,"fontHalfPoints":22,"exactHeightTwips":None}))

    def test_diagram_general_contractor_candidate_never_applies_to_other_role_or_signature(self):
        item={"key":"Субподрядчик по договору","value":"ООО «Условный Луг»","sourceType":"contract",
              "diagramRole":"Генподрядчик","formalRole":"Субподрядчик"}
        hint={"label":"Лицо, осуществляющее строительство","placement":"right","outputSlot":{"id":"a"},
              "participantRoles":["Подрядчик","Генподрядчик"]}
        self.assertTrue(mapped_cover.allowed_hint(hint,item))
        self.assertIn("Генподрядчик; договор: Субподрядчик",mapped_plan.display_value(item))
        self.assertFalse(mapped_cover.allowed_hint(dict(hint,label="Представитель лица, осуществляющего строительство"),item))
        self.assertFalse(mapped_cover.allowed_hint(dict(hint,label="Застройщик"),item))
        self.assertFalse(mapped_cover.allowed_hint(hint,dict(item,diagramRole="Заказчик")))
        self.assertFalse(mapped_cover.allowed_hint(hint,{k:v for k,v in item.items() if k!="diagramRole"}))
