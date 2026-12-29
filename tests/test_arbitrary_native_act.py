import io
import unittest
from docx import Document
from test_shared_library import session,project,upload
from test_pending_typed_blank import word


class ArbitraryNativeAct(unittest.TestCase):
    def test_generic_act_title_and_request_not_support_specific(self):
        c=session();p=project(c,'Объект Заря')
        raw=word('Акт входного контроля материалов','Объект: {{Объект}}','Материал: {{Материал}}','Дата: {{Дата}}','Подписант: {{Подписант}}')
        result=c.post(p+'/upload',params={'scope':'organization','block':'company'},files={'file':('Акт входного контроля материалов.docx',raw)}).raise_for_status().json()
        card=c.get(p+'/docs/'+result['uploaded']).raise_for_status().json()
        self.assertIn(card['kind'],{'act_form','custom_form'})
        r=c.post(p+'/command',json={'query':'Составь акт входного контроля материалов на кабель ВВГнг 3х2,5','automatic':True}).raise_for_status().json()
        self.assertEqual(r['result']['kind'],'draft',r['result'])
        d=r['project']['drafts'][-1]
        self.assertEqual(d['type'],'custom')
        self.assertEqual(d['activeTemplate'],card['id'],d)
        self.assertTrue(d.get('artifact'),(d.get('warnings'),d.get('failure')))
        out=c.get(p+'/orders/'+d['id']+'/word')
        self.assertEqual(out.status_code,200,out.text[:300] if out.status_code!=200 else '')
        text='\n'.join(p.text for p in Document(io.BytesIO(out.content)).paragraphs)
        self.assertIn('Акт входного контроля материалов',text)
        self.assertNotIn('монтаже опоры',text)
        self.assertEqual(c.get(p+'/docs/'+card['id']+'/file').content,raw)

    def test_confirmed_generic_act_must_not_reuse_old_value(self):
        c=session();p=project(c,'Объект Кедр')
        title='Акт входного контроля материалов'
        old='Материал: кабель старой поставки 715849 м'
        doc=Document(io.BytesIO(word(title,'Объект: {{Объект}}','Материал: {{Материал}}','Дата: {{Дата}}','Подписант: {{Подписант}}')))
        doc.sections[0].footer.paragraphs[0].text=old
        b=io.BytesIO();doc.save(b);raw=b.getvalue()
        card=upload(c,p,title+'.docx',raw,'organization','company','custom_form',confirm=True)
        r=c.post(p+'/command',json={'query':'Составь акт входного контроля материалов на кабель ВВГнг 3х2,5','automatic':True}).raise_for_status().json()
        self.assertEqual(r['result']['kind'],'clarify',r['result'])
        self.assertFalse(r['project']['drafts'])
        self.assertIn('прежних данных',r['result']['answer'])
        self.assertEqual(c.get(p+'/docs/'+card['id']+'/file').content,raw)

    def test_explicit_legacy_act_does_not_use_an_unrelated_native_title(self):
        c=session();p=project(c,'Объект Ива')
        raw=word('Акт входного контроля материалов','Объект: {{Объект}}','Материал: {{Материал}}')
        card=upload(c,p,'Акт входного контроля материалов.docx',raw,'organization','company','custom_form',confirm=True)
        response=c.post(p+'/orders',json={'type':'act','query':'Подготовить акт монтажа опоры','template':card['id'],'templateRevision':card['revision'],'partial':True})
        if response.status_code==200:
            draft=response.json()['project']['drafts'][-1]
            self.assertFalse(draft.get('artifact'),draft)
            self.assertIn(c.get(p+'/orders/'+draft['id']+'/word').status_code,{404,409})
        else:
            self.assertIn(response.status_code,{400,409,422})


if __name__=='__main__':
    unittest.main()
