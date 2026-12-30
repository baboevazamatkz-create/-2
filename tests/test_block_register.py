"""Exercise the real project API, native uploads, and output routing on isolated data."""
import io
import unittest
from docx import Document
from test_pending_typed_blank import word

from test_shared_library import session, project, upload
from server import block_register, letter_signatory, letter_addressee
from server.evidence import Evidence


class BlockRegister(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,'Объект Берег')

    def create(self,key,kind,name,typ='organization'):
        self.c.post(self.p+'/blocks',json=dict(id=key,type=typ,kind=kind,name=name,x=400,y=250,pinned=False)).raise_for_status()

    def read(self,key):
        return self.c.get(self.p+'/blocks/'+key+'/register').raise_for_status().json()

    def confirm(self,key,**values):
        form=self.read(key)
        result=self.c.post(self.p+'/blocks/'+key+'/register',json={'values':{**form['values'],**values},'expectedRevision':form['revision']})
        return result.raise_for_status().json()['project']

    def test_manual_card_revision_identity_validation_and_draft_provenance(self):
        self.create('client','Заказчик','ООО «Парус»')
        p=self.confirm('client',ИНН='7701234567',ОГРН='1027701234567',**{'Юридический адрес':'ул. Парусная, 1'})
        form=self.read('client')
        self.assertTrue(form['confirmed'])
        self.assertEqual(form['values']['ИНН'],'7701234567')
        graph=Evidence(p,'')
        vals=graph.participants('Заказчик')
        self.assertEqual(vals[0]['value'],'ООО «Парус»')
        self.assertEqual(vals[0]['blockRegister'],'client')
        self.assertEqual(vals[0]['doc'],'request')
        old=self.c.post(self.p+'/blocks/client/register',json={'values':form['values'],'expectedRevision':''})
        self.assertEqual(old.status_code,409)
        bad=self.c.post(self.p+'/blocks/client/register',json={'values':{**form['values'],'БИК':'abc'},'expectedRevision':form['revision']})
        self.assertGreaterEqual(bad.status_code,400)
        self.create('client2','Заказчик','ООО «Ива»')
        p=self.confirm('client2',ИНН='7709876543')
        self.assertEqual(Evidence(p,'').participants('Заказчик'),[])

    def test_native_card_pending_suggestions_and_separate_source_registry(self):
        self.create('client','Заказчик','ООО «Парус»')
        raw='Карточка предприятия\nЗаказчик: ООО «Парус»\nИНН: 7701234567\nБИК: 044525001\nГенеральный директор: Иванов Иван Иванович\n'.encode()
        doc=upload(self.c,self.p,'Карточка организации Парус.txt',raw,'project','root','card',confirm=False)
        form=self.read('client')
        self.assertEqual(form['values']['ИНН'],'7701234567',form)
        self.assertEqual(form['values']['БИК'],'044525001',form)
        self.assertEqual(form['values']['Генеральный директор'],'Иванов Иван Иванович',form)
        self.assertFalse(form['confirmed'])
        self.assertEqual(self.read('company')['values']['ИНН'],'')
        project=self.confirm('client')
        self.assertTrue(any(d['id']==doc['id'] for d in project['docs']))
        self.assertEqual(self.read('client')['values']['ИНН'],'7701234567')

    def test_confirmed_sender_and_recipient_card(self):
        self.create('client','Заказчик','ООО «Парус»')
        self.confirm('client',**{'Юридический адрес':'Парусная, 1'})
        p=self.confirm('company',**{'Генеральный директор':'Иванов Иван Иванович'})
        graph=Evidence(p,'Составь письмо на заказчика об авансе')
        rec=letter_addressee.resolve(graph,None)
        self.assertIn('ООО «Парус»',rec['confirmed']['value'],rec)
        self.assertIn('Парусная, 1',rec['confirmed']['value'])
        sign=letter_signatory.executive(graph,None)
        self.assertEqual(sign['confirmed']['value'],'Генеральный директор · Иванов Иван Иванович')

    def test_requisites_need_exact_role_label_and_specific_field(self):
        self.create('client','Заказчик','ООО «Парус»')
        p=self.confirm('client',ИНН='7701234567',КПП='770101001',БИК='044525001',**{'Расчётный счёт':'40702810000000000001'})
        graph=Evidence(p,'')
        def values(label,roles):
            return block_register.hinted_value(graph,{'label':label,'participantRoles':roles,'canonical':'Реквизиты'})
        self.assertEqual(values('ИНН заказчика',['Заказчик'])[0]['value'],'7701234567')
        self.assertEqual(values('БИК заказчика',['Заказчик'])[0]['value'],'044525001')
        self.assertEqual(values('р/с заказчика',['Заказчик'])[0]['value'],'40702810000000000001')
        self.assertIn('КПП: 770101001',values('ИНН/КПП заказчика',['Заказчик'])[0]['value'])
        self.assertFalse(values('ИНН',[]))
        self.assertFalse(values('ИНН',['Заказчик','Генподрядчик']))
        self.assertFalse(values('ИНН генподрядчика',['Генподрядчик']))

    def test_native_slot_role_qualifier_never_falls_back_to_company_name(self):
        self.create("client","Заказчик","ООО «Парус»")
        self.confirm("client")
        p=self.confirm("company",ИНН="7701234567",БИК="044525001")
        graph=Evidence(p,"")
        def value(key,label,kind="custom"):
            return block_register.direct_value(graph,{"slots":[{"key":key,"label":label,"raw":label}]},key,kind)
        self.assertEqual(value("Заказчик","Заказчик")[0]["value"],"ООО «Парус»")
        self.assertEqual(value("Заказчик","Генеральный директор заказчика"),[])
        self.assertEqual(value("Реквизиты","ИНН заказчика"),[])
        self.assertIn("ИНН: 7701234567",value("Реквизиты организации","Реквизиты организации","correspondence")[0]["value"])
        self.assertEqual(value("Реквизиты","ИНН"),[])

    def test_verified_role_label_falls_back_until_register_is_confirmed(self):
        self.create("client","Заказчик","ООО «Парус»")
        raw=("Договор: Д-601\nГенподрядчик: Фиктивный Маяк\nЗаказчик: ООО «Парус»\n"
             "Реквизиты заказчика: БИН 000000000007\nОбъект: Объект Берег\n").encode()
        upload(self.c,self.p,"Договор.txt",raw,"project","site","contract")
        form=Document()
        form.add_heading("Коммерческое предложение")
        form.add_paragraph("Реквизиты заказчика: {{Реквизиты}}")
        form.add_paragraph("{{Дополнительные работы}}")
        output=io.BytesIO();form.save(output)
        template=upload(self.c,self.p,"Бланк КП.docx",output.getvalue(),"organization","company","offer_form")
        def draft():
            return self.c.post(self.p+"/orders",json={"type":"offer","query":"КП на ремонт кабельной линии","template":template["id"],"partial":True}).raise_for_status().json()["project"]["drafts"][-1]
        self.assertEqual(draft()["fields"]["Реквизиты"]["value"],"БИН 000000000007")
        self.confirm("client")
        self.assertIsNone(draft()["fields"]["Реквизиты"])

    def test_archive_type_and_explicit_assignment(self):
        blocks=[dict(id='a',type='pto'),dict(id='s',type='supply')]
        order=dict(id='x',type='custom',query='Составь акт испытаний',artifact={'sha256':'ok'})
        p={'blocks':blocks,'drafts':[order]}
        block_register.assign_archive(p,order)
        self.assertEqual(order['archiveBlock'],'a')
        self.assertEqual(block_register.archive(p,blocks[0]),[order])
        self.assertEqual(block_register.archive(p,blocks[1]),[])
        blocks.append(dict(id='b',type='pto'))
        self.assertEqual(block_register.archive(p,blocks[0]),[order])
        next_order=dict(id='new',type='aosr',query='АОСР',artifact={'sha256':'ok'})
        self.assertEqual(block_register.destination(p,next_order),'')
        next_order['block']='b'
        self.assertEqual(block_register.destination(p,next_order),'b')

    def test_generated_word_uses_register_and_appears_in_department_only(self):
        self.create('client','Заказчик','ООО «Парус»')
        self.confirm('client')
        self.confirm('company',**{'Генеральный директор':'Иванов Иван Иванович'})
        self.create('department','','Отдел ПТО','pto')
        self.create('warehouse','','Снабжение','supply')
        raw=word('Акт входного контроля материалов','Заказчик: {{Заказчик}}')
        upload(self.c,self.p,'Акт входного контроля материалов.docx',raw,'organization','company','custom_form',confirm=True)
        outcome=self.c.post(self.p+'/command',json={'query':'Составь акт входного контроля материалов на кабель','automatic':True}).raise_for_status().json()
        self.assertEqual(outcome['result']['kind'],'draft',outcome['result'])
        d=outcome['project']['drafts'][-1]
        self.assertEqual(d['fields']['Заказчик']['value'],'ООО «Парус»',d['fields'])
        output=self.c.get(self.p+'/orders/'+d['id']+'/word').raise_for_status()
        content='\n'.join(p.text for p in Document(io.BytesIO(output.content)).paragraphs)
        self.assertIn('ООО «Парус»',content)
        self.assertTrue(any(a['id']==d['id'] for a in self.read('department')['archive']))
        self.assertFalse(self.read('warehouse')['archive'])
        self.assertFalse(self.read('client')['archive'])
