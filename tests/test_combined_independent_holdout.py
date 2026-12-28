"""Independent cross-feature HTTP acceptance with one synthetic project."""
import io
import json
import unittest
from datetime import date
from zipfile import ZipFile

from server import forms
from test_derived_grounding import specimen
from test_letter_sample import letter, OLD_SIGNATURE
from test_mapped_plan import table_file
from test_shared_library import project, session, upload
from test_table_sample import shape


def visible(word):
    with ZipFile(io.BytesIO(word)) as z:
        return "\n".join(forms.content(p) for p in forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))


class CombinedIndependentHoldout(unittest.TestCase):
    def test_unrelated_form_selection_recipient_executive_and_project_not_actual(self):
        c=session()
        p=project(c,"Стенд Кедровый-47")
        raw_letter=letter("Удаляемый адресат", "УДАЛЯЕМЫЙ-МАРКЕР")
        r=c.post(p+"/upload",params={"scope":"organization"},files={"file":("Образец сообщения.docx",raw_letter)}).raise_for_status().json()
        stationery=r["uploaded"]
        raw_act=specimen("Акт освидетельствования скрытых работ")
        act=upload(c,p,"Форма производственного акта.docx",raw_act,"organization","company","other",confirm=False)
        agreement=upload(c,p,"Действующий договор.txt",(
            "Договор: У-544\nОбъект: Стенд Кедровый-47\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Заказчик: ООО «Речной Уровень»\nРеквизиты заказчика: ИНН 1111222233\n"
            "Подписант: Заменённый Иван Николаевич").encode(),"project","site","contract")
        own_card=upload(c,p,"Карточка своей организации.txt",(
            "Генподрядчик: ООО «Фиктивный Маяк»\nГенеральный директор: Учебная Марина Львовна"
        ).encode(),"organization","company","card")
        plan=upload(c,p,"Рабочая ведомость по облицовке.xlsx",table_file([
            ["Устройство облицовки колонн","К-47","Плита А-17",42.6,"м2","АР-47"],
            ["Устройство облицовки колонн","К-48","ПЛИТА-НЕ-БРАТЬ",92.4,"м2","АР-48"],
        ]),"project","site","design")

        def ask(query):
            result=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
            self.assertEqual(result["result"]["kind"],"draft",result["result"])
            return next(d for d in result["project"]["drafts"] if d["id"]==result["result"]["draft"])

        def output(draft):
            path=p+"/orders/"+draft["id"]
            word=c.get(path+"/word").raise_for_status().content
            with ZipFile(io.BytesIO(c.get(path+"/package").raise_for_status().content)) as z:
                self.assertEqual(z.read("draft.docx"),word)
                manifest=json.loads(z.read("manifest.json"))
            return path,word,manifest

        message=ask("Составь письмо в адрес заказчика о согласовании площадки разгрузки")
        self.assertEqual(message["activeTemplate"],stationery,message["warnings"])
        self.assertFalse(message.get("mappedPlan"))
        self.assertEqual(message["fields"]["Адресат"]["doc"],agreement["id"])
        self.assertEqual(message["fields"]["Подписант"]["doc"],own_card["id"])
        self.assertEqual(message["fields"]["Дата"]["value"],date.today().strftime("%d.%m.%Y"))
        murl,mword,mmanifest=output(message)
        mtext=visible(mword)
        self.assertIn("ООО «Речной Уровень» · ИНН 1111222233",mtext)
        self.assertIn("Учебная Марина Львовна",mtext)
        self.assertIn("ООО «Фиктивный Маяк»",mtext)
        for old in ("Удаляемый адресат","УДАЛЯЕМЫЙ-МАРКЕР","Заменённый Иван Николаевич","ПЛИТА-НЕ-БРАТЬ","⟦","{{"):
            self.assertNotIn(old,mtext)
        self.assertFalse(mmanifest["sources"][agreement["id"]]["originalIncluded"])
        self.assertFalse(mmanifest["sources"][own_card["id"]]["originalIncluded"])
        with ZipFile(io.BytesIO(mword)) as z:
            images=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            # An isolated synthetic blue rectangle is not a proven company logo.
            self.assertNotIn(OLD_SIGNATURE,images)

        preparation=ask("Подготовь АОСР на устройство облицовки колонн К-47")
        self.assertEqual(preparation["activeTemplate"],act["id"],preparation["warnings"])
        self.assertFalse(preparation.get("letterAddressee"))
        self.assertFalse(preparation.get("letterExecutive"))
        self.assertIsNone(preparation["fields"]["Подписант"])
        self.assertIsNone(preparation["fields"]["Дата работ"])
        self.assertIsNone(preparation["fields"]["Объём — факт"])
        self.assertEqual(preparation["mappedPlan"]["slots"]["Объём — проект"]["value"],"42,6 м²")
        self.assertEqual(preparation["mappedPlan"]["slots"]["Объём — проект"]["doc"],plan["id"])
        aurl,aword,amanifest=output(preparation)
        self.assertEqual(shape(aword),shape(raw_act))
        self.assertEqual(amanifest["mappedPlan"],preparation["mappedPlan"])
        atext=visible(aword)
        self.assertIn("[ПРОЕКТ · не факт] 42,6 м²",atext)
        self.assertIn("[уточнить]",atext)
        self.assertNotIn("⟦",atext)
        self.assertIn("Объём — факт",amanifest["missing"])
        for old in ("СТАРЫЕ ДАННЫЕ","ПЛИТА-НЕ-БРАТЬ","92,4","Учебная Марина Львовна","Заменённый Иван Николаевич"):
            self.assertNotIn(old,atext)
        self.assertEqual(c.get(p+"/docs/"+stationery+"/file").content,raw_letter)
        self.assertEqual(c.get(p+"/docs/"+act["id"]+"/file").content,raw_act)

        # Preserve the generated act as an inactive artifact: the active draft
        # is automatically reassembled after source changes.
        ask("Составь письмо заказчику о согласовании времени разгрузки")
        c.post(p+"/docs/"+plan["id"]+"/review",json={
            "status":"rejected","version":plan["revision"],"facts":[]
        }).raise_for_status()
        self.assertEqual(c.get(aurl+"/word").status_code,409)
        self.assertEqual(c.get(aurl+"/package").status_code,409)
        self.assertEqual(c.get(murl+"/word").raise_for_status().content,mword)

        # An active draft may regenerate automatically, but must never serve
        # the previous quantity or its previous Word/ZIP after revocation.
        newer=upload(c,p,"Новая проектная ведомость.xlsx",table_file([
            ["Устройство облицовки колонн","К-47","Плита А-19",43.1,"м2","АР-49"],
        ]),"project","site","design")
        updated=ask("Подготовь АОСР на устройство облицовки колонн К-47")
        self.assertIn("Объём — проект",updated["mappedPlan"]["slots"],(updated["mappedPlan"],updated["warnings"],newer["warnings"],newer["facts"]))
        self.assertEqual(updated["mappedPlan"]["slots"]["Объём — проект"]["value"],"43,1 м²")
        updated_url,_,_=output(updated)
        c.post(p+"/docs/"+newer["id"]+"/review",json={
            "status":"rejected","version":newer["revision"],"facts":[]
        }).raise_for_status()
        refreshed=c.get(updated_url+"/word")
        self.assertIn(refreshed.status_code,(200,409))
        if refreshed.status_code==200:
            self.assertNotIn("43,1",visible(refreshed.content))
            self.assertNotIn("42,6",visible(refreshed.content))
            with ZipFile(io.BytesIO(c.get(updated_url+"/package").raise_for_status().content)) as z:
                manifest=json.loads(z.read("manifest.json"))
                self.assertFalse(any(v["basisType"]=="plan" for v in manifest.get("mappedPlan",{}).get("context",[])))


if __name__=="__main__":
    unittest.main()
