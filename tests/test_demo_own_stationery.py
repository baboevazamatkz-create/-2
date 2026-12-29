from pathlib import Path
import io, json, unittest
from docx import Document
from test_shared_library import session, project, upload
from server import correspondence, workflow

QUERY='Подготовь письмо заказчику с просьбой выделить помещение для хранения оборудования и согласовать режим доступа'

def native(brand='SYNTHETIC API ACCEPTANCE / TEST',extra=''):
    doc=Document(); doc.sections[0].header.paragraphs[0].text=brand
    for text in ('Фирменный бланк письма','{{Адресат}}','{{Дата}}','{{Текст письма}}','Подпись: {{Подписант}}'):
        doc.add_paragraph(text)
    doc.add_table(rows=1,cols=1).cell(0,0).text='FORM-REGISTRY-20261229'
    if extra: doc.add_paragraph(extra)
    b=io.BytesIO(); doc.save(b); return b.getvalue()

class DemoOwnStationery(unittest.TestCase):
    def demo(self):
        c=session(); p=c.post('/api/example').raise_for_status().json()['project']
        self.assertEqual(p['sample'],'orbit'); self.assertFalse(p.get('own'))
        return c,'/api/p/'+p['id']
    def ask(self,c,p):
        r=c.post(p+'/command',json={'query':QUERY,'automatic':True}).raise_for_status().json()
        return next((d for d in r['project']['drafts'] if d['id']==r['result'].get('draft')),None),r['result']
    def pick(self,c,p,name,raw,block='company',confirm=False):
        return upload(c,p,name,raw,'organization',block,'letter_form',confirm=confirm)
    def good(self,c,p,card):
        d,r=self.ask(c,p); self.assertIsNotNone(d,r); self.assertEqual(d['activeTemplate'],card['id'],d.get('warnings'))
        self.assertTrue(d['artifact'],d.get('failure')); self.assertIsNone(d['fields']['Подписант'])
        word=c.get(p+'/orders/'+d['id']+'/word').raise_for_status().content
        t=' '.join(x.text for x in Document(io.BytesIO(word)).paragraphs)
        self.assertNotIn('Тестов',t); self.assertIn('помещени',t.casefold()); return d
    def test_demo_pending_native_then_review(self):
        c,p=self.demo(); card=self.pick(c,p,'API-letter-form.docx',native())
        original=c.get(p+'/docs/'+card['id']).json(); self.assertEqual(original['kind'],'letter_form'); self.assertEqual(original['status'],'review')
        first=self.good(c,p,card)
        current=c.get(p+'/docs/'+card['id']).json(); self.assertEqual(current['status'],'review')
        c.post(p+'/docs/'+card['id']+'/review',json={'status':'confirmed','version':current['revision'],'facts':[]}).raise_for_status()
        second=self.good(c,p,card)
        self.assertNotEqual(first['id'],second['id'])
        self.assertEqual(c.get(p+'/orders/'+first['id']+'/word').status_code,409)
    def test_demo_foreign_and_conflicting_own_block(self):
        c,p=self.demo(); wrong=self.pick(c,p,'Чужой бланк.docx',native('ООО «Другой Владелец»'))
        d,r=self.ask(c,p); self.assertTrue(not d or d.get('activeTemplate')!=wrong['id'] and not d.get('artifact'),r)
        customer=self.pick(c,p,'Бланк клиента.docx',native('Синтетический клиент'),'client',True)
        d,r=self.ask(c,p); self.assertTrue(not d or d.get('activeTemplate')!=customer['id'] and not d.get('artifact'),r)
        c.post(p+'/blocks',json={'id':'company2','type':'organization','kind':'Генподрядчик','name':'ООО «Второй»','x':0,'y':0}).raise_for_status()
        own=self.pick(c,p,'Бланк собственный.docx',native('SYNTHETIC OWN'))
        d,r=self.ask(c,p); self.assertTrue(not d or d.get('activeTemplate')!=own['id'] and not d.get('artifact'),r)
    def test_completed_data_in_table_or_old_request_id_not_blank(self):
        c,p=self.demo()
        for idx,cell in enumerate(("Иванов Иван Иванович, подпись", "LETTER-OUT-20261229")):
            doc=Document(io.BytesIO(native())); doc.tables[0].cell(0,0).text=cell
            payload=io.BytesIO(); doc.save(payload)
            wrong=self.pick(c,p,f"Недопустимый бланк {idx}.docx",payload.getvalue(),confirm=True)
            d,r=self.ask(c,p); self.assertTrue(not d or d.get("activeTemplate")!=wrong["id"] and not d.get("artifact"),r)
    def test_non_demo_unique_contractor_not_own(self):
        c=session(); p=c.post('/api/projects',json={'project':{'name':'Без владельца'},'blocks':[{'id':'site','type':'object','name':'Участок'},{'id':'company','type':'organization','kind':'Генподрядчик','name':'ООО «Другой»'}]}).raise_for_status().json()['project']; p='/api/p/'+p['id']
        card=self.pick(c,p,'API-letter-form.docx',native(),confirm=True)
        d,r=self.ask(c,p); self.assertTrue(not d or d.get('activeTemplate')!=card['id'] and not d.get('artifact'),r)
    def test_explicit_owner_pending_clean_native(self):
        c=session(); p=project(c,'Новый проект'); card=self.pick(c,p,'API-letter-form.docx',native()); self.good(c,p,card)
    def test_demo_multiple_clean_forms_ambiguous(self):
        c,p=self.demo(); self.pick(c,p,'Первая форма.docx',native('SYNTHETIC 1'),confirm=True); self.pick(c,p,'Вторая форма.docx',native('SYNTHETIC 2'))
        d,r=self.ask(c,p); self.assertTrue(not d or not d.get('artifact'),r)

if __name__=='__main__': unittest.main()
