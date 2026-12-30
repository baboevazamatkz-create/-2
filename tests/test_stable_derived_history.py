"""Repeated native-form requests must not revoke unrelated existing drafts."""
import unittest
from fastapi import HTTPException
from server import dossier, table_sample
from test_shared_library import session, project, upload
from test_automatic_form_selection import native_form, HIDDEN


class StableDerivedHistory(unittest.TestCase):
    def test_request_link_is_not_document_revocation(self):
        project={'docs':[]}
        draft={'type':'custom','activeTemplate':'builtin','fields':{},
               'linkEvidence':[{'doc':'request','key':'Адресат','value':'Введено пользователем'}]}
        self.assertEqual(dossier.delivery_index(project,draft),{})
        draft['linkEvidence'].append({'doc':'revoked-original','key':'Адресат'})
        with self.assertRaises(HTTPException) as e:
            dossier.delivery_index(project,draft)
        self.assertEqual(e.exception.status_code,409)

    def test_two_unrelated_work_orders_share_only_original_not_query(self):
        c=session();p=project(c,'Учебный объект')
        original=native_form(HIDDEN,'Данные прежнего объекта',cols=8,position=4)
        specimen=upload(c,p,'Собственная форма АОСР.docx',original,'organization','company','other',confirm=False)
        orders=[]
        for q in ('Подготовь АОСР на армирование плиты','Подготовь АОСР на монтаж трубы'):
            response=c.post(p+'/command',json={'query':q,'automatic':True}).raise_for_status().json()
            self.assertEqual(response['result']['kind'],'draft',response['result'])
            draft=next(d for d in response['project']['drafts'] if d['id']==response['result']['draft'])
            self.assertEqual(draft['stage'],'verified',draft.get('warnings'))
            self.assertEqual(draft['activeTemplate'],specimen['id'])
            url=p+'/orders/'+draft['id']+'/word'
            data=c.get(url).raise_for_status().content
            orders.append((url,data))
        for url,old in orders:
            self.assertEqual(c.get(url).raise_for_status().content,old)
        self.assertEqual(c.get(p+'/docs/'+specimen['id']+'/file').content,original)
        detail=c.get(p+'/docs/'+specimen['id']).raise_for_status().json()
        self.assertTrue(table_sample.meta_for(detail,'Подготовь АОСР на армирование плиты'))
        self.assertTrue(table_sample.meta_for(detail,'Подготовь АОСР на монтаж трубы'))
        # A modified revision is never allowed to resurrect old proof.
        self.assertIsNone(table_sample.meta_for(dict(detail,revision='different'),'Подготовь АОСР на армирование плиты'))
