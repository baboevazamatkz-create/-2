from pathlib import Path
import io,json,unittest
from datetime import date
from server import correspondence
from zipfile import ZipFile
from docx import Document
from test_shared_library import session,project,upload

def word(*lines):
    doc=Document()
    for text in lines: doc.add_paragraph(text)
    raw=io.BytesIO(); doc.save(raw); return raw.getvalue()

def aosr(extra=''):
    lines=['Акт освидетельствования скрытых работ','Объект: {{Объект}}','Заказчик: {{Заказчик}}','Генподрядчик: {{Генподрядчик}}','Работы: {{Работы}}','Дата работ: {{Дата работ}}','Чертёж: {{Чертёж}}','Материал: {{Материал}}']
    if extra: lines.append(extra)
    return word(*lines)

def offer(brand='ООО «Фиктивный Маяк»',extra=''):
    lines=[brand,'Коммерческое предложение','Кому: {{Заказчик}}','Дополнительная работа: {{Работы}}','Стоимость: {{Сумма}}']
    if extra: lines.append(extra)
    return word(*lines)

class NativeTyped(unittest.TestCase):
    def demo(self):
        c=session(); p=c.post('/api/example').raise_for_status().json()['project']; return c,'/api/p/'+p['id']
    def ask(self,c,p,q):
        r=c.post(p+'/command',json={'query':q,'automatic':True}).raise_for_status().json()
        d=next((d for d in r['project']['drafts'] if d['id']==r['result'].get('draft')),None); return d,r['result']
    def pick(self,c,p,name,raw,kind,block='company'):
        return upload(c,p,name,raw,'organization',block,kind,confirm=False)
    def check(self,c,p,card,q):
        d,r=self.ask(c,p,q); self.assertIsNotNone(d,r); self.assertEqual(d['activeTemplate'],card['id'],d.get('warnings')); self.assertTrue(d['artifact'],d); self.assertTrue(d['layoutOnly'])
        original=c.get(p+'/docs/'+card['id']).json(); self.assertEqual(original['status'],'review'); self.assertEqual(original['facts'],card['facts'])
        loc=p+'/orders/'+d['id']; raw=c.get(loc+'/word').raise_for_status().content
        with ZipFile(io.BytesIO(c.get(loc+'/package').raise_for_status().content)) as archive:
            manifest=json.loads(archive.read('manifest.json')); self.assertTrue(manifest['sources'][card['id']]['layoutOnly']); self.assertEqual(archive.read('draft.docx'),raw)
        self.assertFalse(any(x and x.get('doc')==card['id'] for x in d['fields'].values()))
        c.post(p+'/docs/'+card['id']+'/review',json={'status':'rejected','version':original['revision'],'facts':[]}).raise_for_status()
        self.assertEqual(c.get(loc+'/word').status_code,409); self.assertEqual(c.get(loc+'/package').status_code,409)
        return d
    def test_pending_aosr_on_demo(self):
        c,p=self.demo(); card=self.pick(c,p,'API-AOSR-form.docx',aosr(),'aosr_form')
        d=self.check(c,p,card,'Подготовь АОСР на монтаж стальной опоры'); self.assertNotEqual(d['activeTemplate'],'builtin')
    def test_pending_offer_on_explicit_own(self):
        c=session(); p=project(c,'Стенд КП'); card=self.pick(c,p,'Мой бланк КП.docx',offer(),'offer_form')
        d=self.check(c,p,card,'Подготовь коммерческое предложение на монтаж фасада'); self.assertIsNone(d['fields']['Сумма'])
    def test_pending_foreign_or_completed_offer_never_used(self):
        c=session(); p=project(c,'Стенд чужого КП')
        for name,raw in [('Чужой КП.docx',offer('ООО «Не наша фирма»')),('Старое КП.docx',offer(extra='Старый адресат Иванов Иван Иванович'))]:
            card=self.pick(c,p,name,raw,'offer_form'); d,r=self.ask(c,p,'Подготовь коммерческое предложение на утепление'); self.assertTrue(not d or (d['activeTemplate']!=card['id'] and not d['artifact']),r)
    def test_native_letter_issue_date_not_delivery_or_work_date(self):
        from test_demo_own_stationery import native
        c=session(); p=project(c,"Дата письма")
        card=self.pick(c,p,"Бланк письма.docx",native(),"letter_form")
        d,r=self.ask(c,p,"Подготовь письмо заказчику с просьбой согласовать поставку 14.01.2027")
        self.assertIsNotNone(d,r); self.assertEqual(d["activeTemplate"],card["id"])
        self.assertEqual(d["fields"]["Дата"]["value"],date.today().strftime("%d.%m.%Y"))
        self.assertIn("местное время",d["fields"]["Дата"]["ref"])
        self.assertNotIn("Дата работ",d["fields"])
        self.assertEqual(correspondence.issue_date("Дата письма: 14.01.2027", "10.01.2027")[0],"14.01.2027")
        self.assertEqual(correspondence.issue_date("Датируй письмо 31.02.2027", "10.01.2027")[0],"")
        self.assertEqual(correspondence.issue_date("Попроси отгрузить 14.01.2027", "10.01.2027")[0],"10.01.2027")
    def test_two_pending_aosr_do_not_choose(self):
        c,p=self.demo(); self.pick(c,p,'Первый АОСР.docx',aosr(),'aosr_form'); self.pick(c,p,'Второй АОСР.docx',word('АОСР','Объект: {{Объект}}','Работы: {{Работы}}','Дата работ: {{Дата работ}}'),'aosr_form'); d,r=self.ask(c,p,'Подготовь АОСР на монтаж стальной опоры'); self.assertTrue(not d or not d['artifact'],r)

if __name__=='__main__':unittest.main()
